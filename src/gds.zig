//! GDSII export: JSON `{lib, cell, user_per_dbu, meters_per_dbu, shapes}`
//! (flat shapes, `gds: [layer, datatype]`) → the bytes of a GDSII stream,
//! dates fixed so the output is deterministic. Optional: `texts`
//! (`{text, layer, datatype, x, y}`) and `srefs` in the top structure, and
//! `structures` (`gds_read`'s format) written verbatim before it.
//! Cites: `python/rla/_ref.py` `gds`, which this matches byte for byte;
//! the GDSII Stream Format manual, release 6.0 (record layout, 8-byte real).
//!
//! Contents:
//! - `pub const Error = error{ OutOfMemory, BadRequest, Overflow, Range }`
//! - `pub fn gds(arena: Allocator, text: []const u8, diag: *Diag) Error![]u8`
//! - `pub fn real8(v: f64) ?[8]u8`

const std = @import("std");
const request = @import("request.zig");
const Allocator = std.mem.Allocator;
const assert = std.debug.assert;
const Diag = request.Diag;
const Value = request.Value;
const Reader = request.Reader;

/// `BadRequest`: malformed request, or a value the stream cannot hold (a
/// layer outside i16, a coordinate outside i32, a non-ASCII name, a record
/// over 65535 bytes); `_ref` fails there too, with `struct.error` or
/// `UnicodeEncodeError`. `Range`: a unit whose base-16 exponent leaves the
/// byte; `_ref` raises Python's own `ValueError` from `bytes()`, and the
/// message here is that one.
pub const Error = error{ OutOfMemory, BadRequest, Overflow, Range };

/// The record length field is a u16 that counts its own 4-byte header.
const record_data_max = std.math.maxInt(u16) - 4;

const Out = struct {
    rd: Reader,
    bytes: std.ArrayList(u8) = .empty,

    fn record(out: *Out, tag: u16, data: []const u8) Error!void {
        if (data.len > record_data_max) return out.rd.fail("record of {d} bytes", .{data.len});
        try out.bytes.ensureUnusedCapacity(out.rd.arena, data.len + 4);
        out.bytes.appendSliceAssumeCapacity(&be(u16, @intCast(data.len + 4)));
        out.bytes.appendSliceAssumeCapacity(&be(u16, tag));
        out.bytes.appendSliceAssumeCapacity(data);
        assert(out.bytes.items.len % 2 == 0);
    }

    /// An ASCII string padded with one NUL to an even length.
    fn str(out: *Out, v: Value) Error![]const u8 {
        const s = try out.rd.string(v, "name");
        for (s) |c| if (c >= 0x80) return out.rd.fail("'{s}' is not ASCII", .{s});
        if (s.len % 2 == 0) return s;
        const padded = try out.rd.arena.alloc(u8, s.len + 1);
        @memcpy(padded[0..s.len], s);
        padded[s.len] = 0;
        return padded;
    }

    fn units(out: *Out, root: Value) Error![16]u8 {
        var both: [16]u8 = undefined;
        for ([2][]const u8{ "user_per_dbu", "meters_per_dbu" }, 0..) |key, i| {
            const v = try out.rd.float(try out.rd.field(root, key), key);
            if (!std.math.isFinite(v)) return out.rd.fail("{s} is not finite", .{key});
            const r = real8(v) orelse {
                try request.note(out.rd.arena, out.rd.diag, "bytes must be in range(0, 256)", .{});
                return error.Range;
            };
            both[i * 8 ..][0..8].* = r;
        }
        return both;
    }

    fn shape(out: *Out, s: Value) Error!void {
        const rd = out.rd;
        const layer_dtype = try rd.pair(try rd.field(s, "gds"), "gds");
        const kind_value = try rd.field(s, "kind");
        const kind = if (kind_value == .string) kind_value.string else "";
        const is_path = std.mem.eql(u8, kind, "path");
        try out.record(if (is_path) 0x0900 else 0x0800, "");
        try out.record(0x0D02, &be(i16, try out.narrow(i16, layer_dtype[0])));
        try out.record(0x0E02, &be(i16, try out.narrow(i16, layer_dtype[1])));
        var xy: std.ArrayList(u8) = .empty;
        if (is_path) {
            try out.record(0x2102, &be(i16, 2));
            try out.record(0x0F03, &be(i32, try out.narrow(i32, try rd.intAt(s, "width"))));
            for (try out.points(s)) |p| try out.point(&xy, p);
        } else if (std.mem.eql(u8, kind, "rect")) {
            const b = try rd.arrayAt(s, "box");
            if (b.len != 4) return rd.fail("box has {d} items, not 4", .{b.len});
            var c: [4]i128 = undefined;
            for (&c, b) |*ci, bi| ci.* = try rd.int(bi, "box");
            // (l, b), (r, b), (r, t), (l, t), (l, b).
            for ([5][2]u8{ .{ 0, 1 }, .{ 2, 1 }, .{ 2, 3 }, .{ 0, 3 }, .{ 0, 1 } }) |k| {
                try out.point(&xy, .{ c[k[0]], c[k[1]] });
            }
        } else {
            const pts = try out.points(s);
            if (pts.len == 0) return rd.fail("polygon without points", .{});
            for (pts) |p| try out.point(&xy, p);
            const last = pts[pts.len - 1];
            if (pts[0][0] != last[0] or pts[0][1] != last[1]) try out.point(&xy, pts[0]);
        }
        assert(xy.items.len % 8 == 0);
        try out.record(0x1003, xy.items);
        try out.record(0x1100, "");
    }

    /// A `gds_read` structure: boundaries, paths, texts, srefs, arefs, as given.
    fn structure(out: *Out, st: Value, date: [12]i16) Error!void {
        const rd = out.rd;
        assert(out.bytes.items.len % 2 == 0);
        try out.record(0x0502, std.mem.sliceAsBytes(&bigEndian(date)));
        try out.record(0x0606, try out.str(try rd.field(st, "name")));
        for (try rd.arrayAt(st, "boundaries")) |b| {
            try out.record(0x0800, "");
            try out.layer(b, 0x0E02);
            try out.xyRecord(try out.points(b));
            try out.record(0x1100, "");
        }
        for (try rd.arrayAt(st, "paths")) |p| {
            try out.record(0x0900, "");
            try out.layer(p, 0x0E02);
            const pathtype = try out.narrow(i16, try rd.intAt(p, "pathtype"));
            try out.record(0x2102, &be(i16, pathtype));
            try out.record(0x0F03, &be(i32, try out.narrow(i32, try rd.intAt(p, "width"))));
            if (pathtype == 4) {
                const ext = try rd.pair(try rd.field(p, "ext"), "ext");
                try out.record(0x3003, &be(i32, try out.narrow(i32, ext[0])));
                try out.record(0x3103, &be(i32, try out.narrow(i32, ext[1])));
            }
            try out.xyRecord(try out.points(p));
            try out.record(0x1100, "");
        }
        for (try rd.arrayAt(st, "texts")) |t| try out.text(t);
        for (try rd.arrayAt(st, "srefs")) |f| try out.ref(f, false);
        for (try rd.arrayAt(st, "arefs")) |f| try out.ref(f, true);
        try out.record(0x0700, "");
    }

    /// TEXT, LAYER, TEXTTYPE, XY, STRING, ENDEL.
    fn text(out: *Out, t: Value) Error!void {
        const rd = out.rd;
        try out.record(0x0C00, "");
        try out.layer(t, 0x1602);
        try out.xyRecord(&.{.{ try rd.intAt(t, "x"), try rd.intAt(t, "y") }});
        try out.record(0x1906, try out.str(try rd.field(t, "text")));
        try out.record(0x1100, "");
    }

    /// SREF|AREF, SNAME, [STRANS, [MAG], [ANGLE]], [COLROW], XY, ENDEL.
    fn ref(out: *Out, f: Value, aref: bool) Error!void {
        const rd = out.rd;
        assert(out.bytes.items.len % 2 == 0);
        try out.record(if (aref) 0x0B00 else 0x0A00, "");
        try out.record(0x1206, try out.str(try rd.field(f, "cell")));
        const mirror = switch (try rd.field(f, "mirror")) {
            .bool => |m| m,
            else => return rd.fail("mirror is not a bool", .{}),
        };
        const mag = try rd.float(try rd.field(f, "mag"), "mag");
        const angle = try rd.float(try rd.field(f, "angle"), "angle");
        if (mirror or mag != 1 or angle != 0) {
            try out.record(0x1A01, &be(u16, if (mirror) 0x8000 else 0));
            if (mag != 1) try out.record(0x1B05, &try out.real(mag));
            if (angle != 0) try out.record(0x1C05, &try out.real(angle));
        }
        if (aref) {
            const cols = try out.narrow(i16, try rd.intAt(f, "cols"));
            const rows = try out.narrow(i16, try rd.intAt(f, "rows"));
            try out.record(0x1302, &(be(i16, cols) ++ be(i16, rows)));
            try out.xyRecord(try out.points(f));
        } else {
            try out.xyRecord(&.{.{ try rd.intAt(f, "x"), try rd.intAt(f, "y") }});
        }
        try out.record(0x1100, "");
    }

    fn layer(out: *Out, e: Value, datatype_tag: u16) Error!void {
        try out.record(0x0D02, &be(i16, try out.narrow(i16, try out.rd.intAt(e, "layer"))));
        const datatype = try out.narrow(i16, try out.rd.intAt(e, "datatype"));
        try out.record(datatype_tag, &be(i16, datatype));
    }

    fn xyRecord(out: *Out, pts: []const [2]i128) Error!void {
        var bytes: std.ArrayList(u8) = .empty;
        try bytes.ensureTotalCapacity(out.rd.arena, pts.len * 8);
        for (pts) |p| try out.point(&bytes, p);
        assert(bytes.items.len == pts.len * 8);
        try out.record(0x1003, bytes.items);
    }

    fn real(out: *Out, v: f64) Error![8]u8 {
        if (!std.math.isFinite(v)) return out.rd.fail("{d} is not finite", .{v});
        return real8(v) orelse {
            try request.note(out.rd.arena, out.rd.diag, "bytes must be in range(0, 256)", .{});
            return error.Range;
        };
    }

    fn points(out: *Out, s: Value) Error![]const [2]i128 {
        const items = try out.rd.arrayAt(s, "points");
        const pts = try out.rd.arena.alloc([2]i128, items.len);
        for (pts, items) |*p, v| p.* = try out.rd.pair(v, "point");
        return pts;
    }

    fn point(out: *Out, xy: *std.ArrayList(u8), p: [2]i128) Error!void {
        try xy.appendSlice(out.rd.arena, &be(i32, try out.narrow(i32, p[0])));
        try xy.appendSlice(out.rd.arena, &be(i32, try out.narrow(i32, p[1])));
    }

    fn narrow(out: *Out, comptime T: type, v: i128) Error!T {
        return std.math.cast(T, v) orelse out.rd.fail("{d} does not fit {s}", .{ v, @typeName(T) });
    }
};

/// Returns the stream for the request, allocated in `arena`.
/// On error, `diag.msg` holds the message.
pub fn gds(arena: Allocator, text: []const u8, diag: *Diag) Error![]u8 {
    const rd: Reader = .{ .arena = arena, .diag = diag };
    const root = try rd.parse(text);
    var out: Out = .{ .rd = rd };
    const date = [12]i16{ 2026, 1, 1, 0, 0, 0, 2026, 1, 1, 0, 0, 0 };
    try out.record(0x0002, &be(i16, 600));
    try out.record(0x0102, std.mem.sliceAsBytes(&bigEndian(date)));
    try out.record(0x0206, try out.str(try rd.field(root, "lib")));
    const units = try out.units(root);
    try out.record(0x0305, &units);
    for (try optional(rd, root, "structures")) |st| try out.structure(st, date);
    try out.record(0x0502, std.mem.sliceAsBytes(&bigEndian(date)));
    try out.record(0x0606, try out.str(try rd.field(root, "cell")));
    for (try rd.arrayAt(root, "shapes")) |s| try out.shape(s);
    for (try optional(rd, root, "texts")) |t| try out.text(t);
    for (try optional(rd, root, "srefs")) |f| try out.ref(f, false);
    try out.record(0x0700, "");
    try out.record(0x0400, "");
    assert(out.bytes.items.len % 2 == 0);
    return out.bytes.items;
}

/// Returns `v` as a GDSII 8-byte real (sign, excess-64 base-16 exponent,
/// 56-bit mantissa), or null when the exponent does not fit its 7 bits
/// plus the sign bit `_ref` ORs it with (Python's `bytes()` refuses it).
/// Asserts that `v` is finite.
pub fn real8(v: f64) ?[8]u8 {
    assert(std.math.isFinite(v));
    if (v == 0) return @splat(0);
    const sign: u8 = if (v < 0) 0x80 else 0;
    var m = @abs(v);
    var e: i32 = 0;
    // Scaling by 16 is exact in binary floating point; the bounds are the
    // f64 range in hex digits (16^256 > max, 16^-270 < min subnormal).
    var steps: u32 = 0;
    while (m >= 1) : (steps += 1) {
        assert(steps < 300);
        m /= 16;
        e += 1;
    }
    while (m < 1.0 / 16.0) : (steps += 1) {
        assert(steps < 600);
        m *= 16;
        e -= 1;
    }
    const scaled = m * 0x1p56;
    // m is in [1/16, 1), so scaled is in [2^52, 2^56), where every f64 is an
    // integer: `_ref`'s round-half-even `round()` has nothing to round.
    assert(@floor(scaled) == scaled);
    const mantissa: u64 = @intFromFloat(scaled);
    assert(mantissa < 1 << 56);
    if (e + 64 < 0 or e + 64 > 255) return null;
    var bytes: [8]u8 = undefined;
    bytes[0] = sign | @as(u8, @intCast(e + 64));
    std.mem.writeInt(u56, bytes[1..8], @intCast(mantissa), .big);
    return bytes;
}

// ---- private ----

/// `obj[key]`'s items, or none when `obj` lacks `key` (`_ref`: `r.get(key, [])`).
fn optional(rd: Reader, obj: Value, key: []const u8) Error![]const Value {
    const v = Reader.fieldOr(obj, key) orelse return &.{};
    return rd.array(v, key);
}

fn be(comptime T: type, v: T) [@sizeOf(T)]u8 {
    var b: [@sizeOf(T)]u8 = undefined;
    std.mem.writeInt(T, &b, v, .big);
    return b;
}

fn bigEndian(v: [12]i16) [12]i16 {
    var out: [12]i16 = undefined;
    for (&out, v) |*o, x| o.* = std.mem.nativeToBig(i16, x);
    return out;
}

test "real8 of the usual units" {
    const milli = [8]u8{ 0x3e, 0x41, 0x89, 0x37, 0x4b, 0xc6, 0xa7, 0xf0 };
    const nano = [8]u8{ 0x39, 0x44, 0xb8, 0x2f, 0xa0, 0x9b, 0x5a, 0x54 };
    try std.testing.expectEqualSlices(u8, &milli, &real8(0.001).?);
    try std.testing.expectEqualSlices(u8, &nano, &real8(1e-9).?);
    try std.testing.expectEqualSlices(u8, &.{ 0xc1, 0x18, 0, 0, 0, 0, 0, 0 }, &real8(-1.5).?);
    try std.testing.expectEqualSlices(u8, &.{ 0x41, 0x10, 0, 0, 0, 0, 0, 0 }, &real8(1).?);
    try std.testing.expectEqualSlices(u8, &@as([8]u8, @splat(0)), &real8(0).?);
    try std.testing.expectEqual(null, real8(1e-90));
}

test "a rect stream matches _ref byte for byte" {
    var arena_state: std.heap.ArenaAllocator = .init(std.testing.allocator);
    defer arena_state.deinit();
    var diag: Diag = .{};
    const out = try gds(arena_state.allocator(),
        \\{"lib":"L","cell":"C","user_per_dbu":0.001,"meters_per_dbu":1e-9,
        \\ "shapes":[{"kind":"rect","gds":[1,0],"box":[0,0,2,1]}]}
    , &diag);
    const want = "000600020258001c010207ea0001000100000000000007ea0001000100000000000000060206" ++
        "4c00001403053e4189374bc6a7f03944b82fa09b5a54001c050207ea0001000100000000000007ea" ++
        "000100010000000000000006060643000004080000060d02000100060e020000002c100300000000" ++
        "0000000000000002000000000000000200000001000000000000000100000000000000000004" ++
        "11000004070000040400";
    var bytes: [want.len / 2]u8 = undefined;
    _ = try std.fmt.hexToBytes(&bytes, want);
    try std.testing.expectEqualSlices(u8, &bytes, out);
}
