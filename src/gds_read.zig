//! GDSII import: the bytes of a stream and a JSON request `{top}` → JSON
//! `{lib, user_per_dbu, meters_per_dbu, structures}`, each structure
//! `{name, boundaries, paths, texts, srefs, arefs}`: the structures reachable
//! from `top` (every one when `top` is null), in file order.
//! Cites: `python/rla/_ref.py` `gds_read`, which this matches message for
//! message; the GDSII Stream Format manual, release 6.0 (record types).
//!
//! Records without geometry (properties, presentation, library tables) are
//! skipped. A record type outside the format is `Unsupported` at once; NODE,
//! BOX, round-ended paths (type 1) and absolute STRANS make a structure
//! `Unsupported` only if it is returned. A malformed stream is `BadGds`.
//!
//! Elements are rows of one flat table; a structure is a range of it, since
//! elements arrive structure by structure. Strings borrow the input bytes.
//!
//! Contents:
//! - `pub const Error = error{ OutOfMemory, BadRequest, Overflow, BadGds, Unsupported,
//!   UnknownCell }`
//! - `pub fn read(arena: Allocator, data: []const u8, req: []const u8, diag: *Diag) Error![]u8`

const std = @import("std");
const request = @import("request.zig");
const Allocator = std.mem.Allocator;
const assert = std.debug.assert;
const Diag = request.Diag;
const Reader = request.Reader;
const Stringify = std.json.Stringify;

/// `BadGds`: a truncated or malformed stream. `Unsupported`: a record type
/// outside the format, or (in a returned structure) NODE, BOX, path type 1,
/// absolute STRANS. `UnknownCell`: `top`, or a reference, names no structure.
/// `BadRequest`/`Overflow`: the request is malformed.
pub const Error = error{ OutOfMemory, BadRequest, Overflow, BadGds, Unsupported, UnknownCell };

const Kind = enum { boundary, path, sref, aref, text, node, box };

/// Fields an element has been given, as `Element.has` bits.
const Field = enum(u8) { layer, datatype, xy, sname, colrow, string };

const Element = struct {
    at: usize,
    kind: Kind,
    has: std.EnumSet(Field) = .empty,
    layer: i16 = 0,
    datatype: i16 = 0,
    pathtype: i16 = 0,
    strans: u16 = 0,
    width: i32 = 0,
    ext: [2]i32 = .{ 0, 0 },
    colrow: [2]i16 = .{ 0, 0 },
    mag: f64 = 1,
    angle: f64 = 0,
    points: [2]u32 = .{ 0, 0 }, // start, len in `Lib.points`
    string: []const u8 = "",
    sname: []const u8 = "",
};

const Structure = struct {
    name: []const u8 = "",
    first: u32, // range in `Lib.elements`
    end: u32 = 0,
    bad: ?[]const u8 = null,
};

const Lib = struct {
    rd: Reader,
    name: []const u8 = "",
    units: [2]f64 = .{ 0, 0 },
    structures: std.ArrayList(Structure) = .empty,
    elements: std.ArrayList(Element) = .empty,
    points: std.ArrayList([2]i32) = .empty,
    index: std.StringHashMapUnmanaged(u32) = .empty,
};

/// Returns the JSON for `data`, allocated in `arena`. On error, `diag.msg` holds the message.
pub fn read(arena: Allocator, data: []const u8, req: []const u8, diag: *Diag) Error![]u8 {
    const rd: Reader = .{ .arena = arena, .diag = diag };
    const root = try rd.parse(req);
    const top: ?[]const u8 = switch (Reader.fieldOr(root, "top") orelse .null) {
        .null => null,
        else => |v| try rd.string(v, "top"),
    };
    var lib: Lib = .{ .rd = rd };
    try records(&lib, data);
    assert(lib.elements.items.len <= data.len / 4);
    const keep = try reachable(&lib, top);
    var aw: std.Io.Writer.Allocating = .init(arena);
    var jw: Stringify = .{ .writer = &aw.writer };
    writeLib(&lib, keep, &jw) catch |e| switch (e) {
        error.WriteFailed => return error.OutOfMemory,
        else => |other| return other,
    };
    return aw.written();
}

// ---- private ----

fn fail(lib: *Lib, err: Error, comptime fmt: []const u8, args: anytype) Error {
    try request.note(lib.rd.arena, lib.rd.diag, fmt, args);
    return err;
}

/// `fail` with `BadGds: `.
fn bad(lib: *Lib, comptime fmt: []const u8, args: anytype) Error {
    return fail(lib, error.BadGds, "BadGds: " ++ fmt, args);
}

/// State of the record walk: the open structure and element, if any.
const Walk = struct {
    cur: ?u32 = null,
    el: ?Element = null,
};

fn records(lib: *Lib, data: []const u8) Error!void {
    var w: Walk = .{};
    var at: usize = 0;
    assert(lib.structures.items.len == 0);
    // Each pass consumes a record of at least 4 bytes: bounded by data.len / 4.
    for (0..data.len / 4 + 1) |_| {
        if (at + 4 > data.len) {
            if (at == data.len) return bad(lib, "no ENDLIB (stream ends at byte {d})", .{at});
            return bad(lib, "truncated record at byte {d}", .{at});
        }
        const n = std.mem.readInt(u16, data[at..][0..2], .big);
        const rt = data[at + 2];
        if (n < 4 or n % 2 != 0) return bad(lib, "record length {d} at byte {d}", .{ n, at });
        if (at + n > data.len) return bad(lib, "truncated record at byte {d}", .{at});
        if (rt == 0x04) {
            if (w.cur != null) return bad(lib, "ENDLIB inside a structure at byte {d}", .{at});
            return;
        }
        try record(lib, &w, rt, data[at + 4 .. at + n], at);
        at += n;
    }
    unreachable;
}

fn skipped(rt: u8) bool {
    return switch (rt) {
        0x00, 0x01, 0x17, 0x1F, 0x20, 0x22, 0x23, 0x26, 0x2A, 0x2B, 0x2C, 0x2E, 0x2F => true,
        0x32, 0x33, 0x34, 0x36, 0x37, 0x38, 0x39, 0x3A, 0x3B => true,
        else => false,
    };
}

fn elementKind(rt: u8) ?Kind {
    return switch (rt) {
        0x08 => .boundary,
        0x09 => .path,
        0x0A => .sref,
        0x0B => .aref,
        0x0C => .text,
        0x15 => .node,
        0x2D => .box,
        else => null,
    };
}

fn record(lib: *Lib, w: *Walk, rt: u8, body: []const u8, at: usize) Error!void {
    assert(body.len % 2 == 0);
    if (skipped(rt)) return;
    switch (rt) {
        0x02 => lib.name = try str(lib, body, at),
        0x03 => {
            if (body.len != 16) {
                return bad(lib, "record 0x03 of {d} bytes at byte {d}", .{ body.len, at });
            }
            lib.units = .{ real8(body[0..8].*), real8(body[8..16].*) };
        },
        0x05 => {
            if (w.cur != null) return bad(lib, "BGNSTR inside a structure at byte {d}", .{at});
            w.cur = @intCast(lib.structures.items.len);
            try lib.structures.append(lib.rd.arena, .{ .first = @intCast(lib.elements.items.len) });
        },
        0x06 => {
            if (w.cur == null or w.el != null) {
                return bad(lib, "STRNAME outside a structure header at byte {d}", .{at});
            }
            lib.structures.items[w.cur.?].name = try str(lib, body, at);
        },
        0x07 => try endStructure(lib, w, at),
        0x11 => {
            const el = w.el orelse return bad(lib, "ENDEL outside an element at byte {d}", .{at});
            try endElement(lib, w.cur.?, el);
            w.el = null;
        },
        else => if (elementKind(rt)) |kind| {
            if (w.cur == null) return bad(lib, "element outside a structure at byte {d}", .{at});
            if (w.el != null) return bad(lib, "element inside another at byte {d}", .{at});
            w.el = .{ .at = at, .kind = kind };
        } else try field(lib, w, rt, body, at),
    }
}

fn endStructure(lib: *Lib, w: *Walk, at: usize) Error!void {
    if (w.cur == null or w.el != null) {
        return bad(lib, "ENDSTR outside a structure at byte {d}", .{at});
    }
    const i = w.cur.?;
    const s = &lib.structures.items[i];
    s.end = @intCast(lib.elements.items.len);
    assert(s.first <= s.end);
    const slot = try lib.index.getOrPut(lib.rd.arena, s.name);
    if (slot.found_existing) return bad(lib, "structure {s} defined twice", .{s.name});
    slot.value_ptr.* = i;
    w.cur = null;
}

/// Payload size of a field record; null: XY (8 per point, at least one) or a string.
fn fieldSize(rt: u8) ?usize {
    return switch (rt) {
        0x0D, 0x0E, 0x16, 0x21, 0x1A => 2,
        0x0F, 0x30, 0x31, 0x13 => 4,
        0x1B, 0x1C => 8,
        else => null,
    };
}

fn field(lib: *Lib, w: *Walk, rt: u8, body: []const u8, at: usize) Error!void {
    switch (rt) {
        0x0D, 0x0E, 0x16, 0x21, 0x1A, 0x0F, 0x30, 0x31, 0x13, 0x1B, 0x1C, 0x10, 0x12, 0x19 => {},
        else => {
            const fmt = "Unsupported: record type 0x{x:0>2} at byte {d}";
            return fail(lib, error.Unsupported, fmt, .{ rt, at });
        },
    }
    const el = if (w.el) |*e| e else {
        return bad(lib, "record 0x{x:0>2} outside an element at byte {d}", .{ rt, at });
    };
    const bad_xy = rt == 0x10 and (body.len == 0 or body.len % 8 != 0);
    const bad_size = if (fieldSize(rt)) |size| body.len != size else bad_xy;
    if (bad_size) {
        return bad(lib, "record 0x{x:0>2} of {d} bytes at byte {d}", .{ rt, body.len, at });
    }
    assert(rt != 0x10 or body.len % 8 == 0);
    const r = std.mem.readInt;
    switch (rt) {
        0x0D => setI16(el, .layer, &el.layer, body),
        0x0E, 0x16 => setI16(el, .datatype, &el.datatype, body),
        0x21 => el.pathtype = r(i16, body[0..2], .big),
        0x1A => el.strans = r(u16, body[0..2], .big),
        0x0F => el.width = r(i32, body[0..4], .big),
        0x30 => el.ext[0] = r(i32, body[0..4], .big),
        0x31 => el.ext[1] = r(i32, body[0..4], .big),
        0x13 => {
            el.colrow = .{ r(i16, body[0..2], .big), r(i16, body[2..4], .big) };
            el.has.insert(.colrow);
        },
        0x1B => el.mag = real8(body[0..8].*),
        0x1C => el.angle = real8(body[0..8].*),
        0x10 => try xy(lib, el, body),
        0x12 => {
            el.sname = try str(lib, body, at);
            el.has.insert(.sname);
        },
        0x19 => {
            el.string = try str(lib, body, at);
            el.has.insert(.string);
        },
        else => unreachable,
    }
}

fn setI16(el: *Element, f: Field, dst: *i16, body: []const u8) void {
    dst.* = std.mem.readInt(i16, body[0..2], .big);
    el.has.insert(f);
}

fn xy(lib: *Lib, el: *Element, body: []const u8) Error!void {
    assert(body.len % 8 == 0);
    const start = lib.points.items.len;
    const n = body.len / 8;
    try lib.points.ensureUnusedCapacity(lib.rd.arena, n);
    for (0..n) |k| {
        const p = body[k * 8 ..][0..8];
        lib.points.appendAssumeCapacity(.{
            std.mem.readInt(i32, p[0..4], .big),
            std.mem.readInt(i32, p[4..8], .big),
        });
    }
    el.points = .{ @intCast(start), @intCast(n) };
    el.has.insert(.xy);
}

/// A string record: trailing NULs dropped; every byte ASCII.
fn str(lib: *Lib, body: []const u8, at: usize) Error![]const u8 {
    const s = std.mem.trimEnd(u8, body, "\x00");
    for (s) |c| if (c >= 0x80) return bad(lib, "non-ASCII string at byte {d}", .{at});
    return s;
}

/// The value of a GDSII 8-byte real, as `_ref`: the 56-bit mantissa rounded to f64, then scaled.
fn real8(b: [8]u8) f64 {
    const m: u64 = std.mem.readInt(u56, b[1..8], .big);
    const e: i32 = @as(i32, b[0] & 0x7F) - 64;
    const v = std.math.ldexp(@as(f64, @floatFromInt(m)), 4 * e - 56);
    assert(std.math.isFinite(v));
    return if (b[0] & 0x80 != 0) -v else v;
}

fn needs(kind: Kind) []const Field {
    return switch (kind) {
        .boundary, .path => &.{ .layer, .datatype, .xy },
        .text => &.{ .layer, .datatype, .xy, .string },
        .sref => &.{ .sname, .xy },
        .aref => &.{ .sname, .colrow, .xy },
        .node, .box => &.{},
    };
}

fn fieldName(f: Field, kind: Kind) []const u8 {
    return switch (f) {
        .layer => "LAYER",
        .datatype => if (kind == .text) "TEXTTYPE" else "DATATYPE",
        .xy => "XY",
        .sname => "SNAME",
        .colrow => "COLROW",
        .string => "STRING",
    };
}

fn endElement(lib: *Lib, cur: u32, el: Element) Error!void {
    for (needs(el.kind)) |f| if (!el.has.contains(f)) {
        const fmt = "BadGds: {t} at byte {d} lacks {s}";
        return fail(lib, error.BadGds, fmt, .{ el.kind, el.at, fieldName(f, el.kind) });
    };
    const want: u32 = switch (el.kind) {
        .text, .sref => 1,
        .aref => 3,
        else => el.points[1],
    };
    if (el.points[1] != want) {
        const fmt = "{t} at byte {d} has {d} points";
        return bad(lib, fmt, .{ el.kind, el.at, el.points[1] });
    }
    const s = &lib.structures.items[cur];
    assert(el.points[1] == want);
    const unsupported: ?[]const u8 = switch (el.kind) {
        .node => "NODE",
        .box => "BOX",
        .path => if (el.pathtype == 0 or el.pathtype == 2 or el.pathtype == 4)
            null
        else
            try lib.rd.arena.print("path type {d}", .{el.pathtype}),
        .sref, .aref => if (el.strans & 0x0006 != 0) "absolute magnification or angle" else null,
        else => null,
    };
    if (unsupported) |why| {
        if (s.bad == null) s.bad = why;
        return;
    }
    try lib.elements.append(lib.rd.arena, el);
}

/// `keep[i]`: structure i is returned. Checks `top` and, in what is kept,
/// unsupported elements and references, in file order.
fn reachable(lib: *Lib, top: ?[]const u8) Error![]bool {
    const all = lib.structures.items;
    const keep = try lib.rd.arena.alloc(bool, all.len);
    @memset(keep, top == null);
    if (top) |t| {
        const first = lib.index.get(t) orelse {
            return fail(lib, error.UnknownCell, "UnknownCell: {s}", .{t});
        };
        // Each structure is pushed once, when first reached: the stack holds at most all.len.
        const stack = try lib.rd.arena.alloc(u32, all.len);
        stack[0] = first;
        keep[first] = true;
        var n: usize = 1;
        while (n > 0) {
            n -= 1;
            const s = all[stack[n]];
            for (lib.elements.items[s.first..s.end]) |el| {
                if (el.kind != .sref and el.kind != .aref) continue;
                const j = lib.index.get(el.sname) orelse continue;
                if (keep[j]) continue;
                keep[j] = true;
                assert(n < stack.len);
                stack[n] = j;
                n += 1;
            }
        }
    }
    for (all, keep) |s, k| {
        if (!k) continue;
        if (s.bad) |why| {
            return fail(lib, error.Unsupported, "Unsupported: {s} in {s}", .{ why, s.name });
        }
        for ([2]Kind{ .sref, .aref }) |kind| for (lib.elements.items[s.first..s.end]) |el| {
            if (el.kind != kind or lib.index.contains(el.sname)) continue;
            const fmt = "UnknownCell: {s} (referenced from {s})";
            return fail(lib, error.UnknownCell, fmt, .{ el.sname, s.name });
        };
    }
    return keep;
}

fn writeLib(lib: *Lib, keep: []const bool, jw: *Stringify) std.Io.Writer.Error!void {
    assert(keep.len == lib.structures.items.len);
    try jw.beginObject();
    try jw.objectField("lib");
    try jw.write(lib.name);
    try jw.objectField("user_per_dbu");
    try float(jw, lib.units[0]);
    try jw.objectField("meters_per_dbu");
    try float(jw, lib.units[1]);
    try jw.objectField("structures");
    try jw.beginArray();
    for (lib.structures.items, keep) |s, k| if (k) try writeStructure(lib, s, jw);
    try jw.endArray();
    try jw.endObject();
}

fn writeStructure(lib: *Lib, s: Structure, jw: *Stringify) std.Io.Writer.Error!void {
    const els = lib.elements.items[s.first..s.end];
    try jw.beginObject();
    try jw.objectField("name");
    try jw.write(s.name);
    const groups = [_]struct { []const u8, Kind }{
        .{ "boundaries", .boundary }, .{ "paths", .path }, .{ "texts", .text },
        .{ "srefs", .sref },          .{ "arefs", .aref },
    };
    for (groups) |g| {
        try jw.objectField(g[0]);
        try jw.beginArray();
        for (els) |el| if (el.kind == g[1]) try writeElement(lib, el, jw);
        try jw.endArray();
    }
    try jw.endObject();
}

fn writeElement(lib: *Lib, el: Element, jw: *Stringify) std.Io.Writer.Error!void {
    const pts = lib.points.items[el.points[0]..][0..el.points[1]];
    assert(pts.len > 0);
    try jw.beginObject();
    switch (el.kind) {
        .boundary, .path => {
            try kv(jw, "layer", el.layer);
            try kv(jw, "datatype", el.datatype);
            if (el.kind == .path) {
                try kv(jw, "pathtype", el.pathtype);
                try kv(jw, "width", el.width);
                try kv(jw, "ext", el.ext);
            }
            try kv(jw, "points", pts);
        },
        .text => {
            try kv(jw, "text", el.string);
            try kv(jw, "layer", el.layer);
            try kv(jw, "datatype", el.datatype);
            try kv(jw, "x", pts[0][0]);
            try kv(jw, "y", pts[0][1]);
        },
        .sref, .aref => {
            try kv(jw, "cell", el.sname);
            try kv(jw, "mirror", el.strans & 0x8000 != 0);
            try jw.objectField("angle");
            try float(jw, el.angle);
            try jw.objectField("mag");
            try float(jw, el.mag);
            if (el.kind == .sref) {
                try kv(jw, "x", pts[0][0]);
                try kv(jw, "y", pts[0][1]);
            } else {
                try kv(jw, "cols", el.colrow[0]);
                try kv(jw, "rows", el.colrow[1]);
                try kv(jw, "points", pts);
            }
        },
        .node, .box => unreachable,
    }
    try jw.endObject();
}

/// A float in scientific notation, so a JSON reader keeps it a float (`1e3`, not `1000`).
fn float(jw: *Stringify, v: f64) std.Io.Writer.Error!void {
    assert(std.math.isFinite(v));
    try jw.print("{e}", .{v});
}

fn kv(jw: *Stringify, key: []const u8, v: anytype) std.Io.Writer.Error!void {
    try jw.objectField(key);
    try jw.write(v);
}

test "a stream written by gds reads back" {
    var arena_state: std.heap.ArenaAllocator = .init(std.testing.allocator);
    defer arena_state.deinit();
    const arena = arena_state.allocator();
    var diag: Diag = .{};
    const bytes = try @import("gds.zig").gds(arena,
        \\{"lib":"L","cell":"C","user_per_dbu":0.001,"meters_per_dbu":1e-9,
        \\ "shapes":[{"kind":"rect","gds":[1,0],"box":[0,0,2,1]}],
        \\ "texts":[{"text":"a","layer":1,"datatype":5,"x":1,"y":1}]}
    , &diag);
    const got = try read(arena, bytes, "{\"top\": \"C\"}", &diag);
    const want =
        \\{"lib":"L","user_per_dbu":1e-3,"meters_per_dbu":1e-9,"structures":[{"name":"C",
    ++
        \\"boundaries":[{"layer":1,"datatype":0,"points":[[0,0],[2,0],[2,1],[0,1],[0,0]]}],
    ++
        \\"paths":[],"texts":[{"text":"a","layer":1,"datatype":5,"x":1,"y":1}],
    ++
        \\"srefs":[],"arefs":[]}]}
    ;
    try std.testing.expectEqualStrings(want, got);
    try std.testing.expectError(error.UnknownCell, read(arena, bytes, "{\"top\": \"D\"}", &diag));
    try std.testing.expectError(error.BadGds, read(arena, bytes[0 .. bytes.len - 4], "{}", &diag));
}
