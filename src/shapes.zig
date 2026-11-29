//! Shape rows (`rla.flatten` output) → rectangles and a per-shape table.
//! Cites: `python/rla/_ref_geometry.py` `rects_of` and `_Shapes`.
//!
//! A rect is itself; a path is one rectangle per Manhattan segment, extended
//! by half its width at both ends (GDS pathtype 2); a polygon is its own
//! region (nonzero rule, orientation-normalised), fractured. Reads validate
//! in `_ref`'s order: coordinates first, then width, then the Manhattan test.
//!
//! Contents:
//! - `pub const limit: i64` (2^61)
//! - `pub const Shape = struct`, `pub const Table = struct`, `Table.rectsOf(t: Table,
//!   i: usize) []const region.Rect`
//! - `pub fn read(rd: Reader, rows: []const Value) region.Error!Table`
//! - `pub fn rectsOf(rd: Reader, row: Value, out: *std.ArrayList(region.Rect))
//!   region.Error!void`
//! - `pub fn coord(rd: Reader, v: Value) region.Error!i64`

const std = @import("std");
const request = @import("request.zig");
const region = @import("region.zig");
const Allocator = std.mem.Allocator;
const assert = std.debug.assert;
const Value = request.Value;
const Reader = request.Reader;
const Rect = region.Rect;
const Error = region.Error;

/// Every coordinate and width lies in `[-limit, limit]`.
pub const limit: i64 = 1 << 61;

/// One row: its rectangles are `Table.rects[first..][0..count]`. `length`
/// is a rect's longer side, a path's centreline length, or a polygon's
/// longer bbox side; `square` marks a rect with `w == h > 0` (a via cut).
pub const Shape = struct {
    name: []const u8,
    layer: []const u8,
    net: ?[]const u8,
    first: u32,
    count: u32,
    length: i64,
    square: bool,
};

/// Every row, in input order, and their rectangles.
pub const Table = struct {
    rows: std.MultiArrayList(Shape),
    rects: []const Rect,

    /// The rectangles of shape `i`.
    pub fn rectsOf(t: Table, i: usize) []const Rect {
        const s = t.rows.slice();
        return t.rects[s.items(.first)[i]..][0..s.items(.count)[i]];
    }
};

/// Reads every row's name, layer, net and rectangles.
pub fn read(rd: Reader, rows: []const Value) Error!Table {
    var table: std.MultiArrayList(Shape) = .empty;
    try table.ensureTotalCapacity(rd.arena, rows.len);
    var rects: std.ArrayList(Rect) = .empty;
    for (rows) |row| {
        const name = try rd.stringAt(row, "name");
        const layer = try rd.stringAt(row, "layer");
        const net_value = Reader.fieldOr(row, "net") orelse Value.null;
        const net = if (net_value == .null) null else try rd.string(net_value, "net");
        const first: u32 = @intCast(rects.items.len);
        try rectsOf(rd, row, &rects);
        const own = rects.items[first..];
        const kind = try rd.stringAt(row, "kind");
        const is_rect = std.mem.eql(u8, kind, "rect");
        const w = if (is_rect) own[0].r - own[0].l else 0;
        const h = if (is_rect) own[0].t - own[0].b else 0;
        table.appendAssumeCapacity(.{
            .name = name,
            .layer = layer,
            .net = net,
            .first = first,
            .count = @intCast(own.len),
            .length = if (is_rect) @max(w, h) else try length(rd, row, kind),
            .square = is_rect and w == h and w > 0,
        });
    }
    assert(table.len == rows.len);
    return .{ .rows = table, .rects = rects.items };
}

/// Appends the rectangles of one row.
pub fn rectsOf(rd: Reader, row: Value, out: *std.ArrayList(Rect)) Error!void {
    const name = if (Reader.fieldOr(row, "name")) |v| (if (v == .string) v.string else "") else "";
    const kind = try rd.stringAt(row, "kind");
    if (std.mem.eql(u8, kind, "rect")) {
        const box = try rd.arrayAt(row, "box");
        if (box.len != 4) return rd.fail("box has {d} items, not 4", .{box.len});
        var v: [4]i64 = undefined;
        for (box, &v) |item, *slot| slot.* = try coord(rd, item);
        const corner: Rect = .{ .l = v[0], .b = v[1], .r = v[0], .t = v[1] };
        const other: Rect = .{ .l = v[2], .b = v[3], .r = v[2], .t = v[3] };
        return out.append(rd.arena, corner.hull(other));
    }
    const pts = try points(rd, row);
    if (std.mem.eql(u8, kind, "path")) return pathRects(rd, row, name, pts, out);
    return polygonRects(rd, name, pts, out);
}

/// Reads `v` as an integer in `[-limit, limit]`.
pub fn coord(rd: Reader, v: Value) Error!i64 {
    const i = try rd.int(v, "coordinate");
    if (i < -limit or i > limit) {
        try request.note(rd.arena, rd.diag, "Overflow: coordinate {d} is outside +-2^61", .{i});
        return error.Overflow;
    }
    return @intCast(i);
}

// ---- private ----

fn points(rd: Reader, row: Value) Error![][2]i64 {
    const items = try rd.arrayAt(row, "points");
    if (items.len == 0) return rd.fail("points is empty", .{});
    const pts = try rd.arena.alloc([2]i64, items.len);
    for (items, pts) |item, *p| {
        const xy = try rd.array(item, "point");
        if (xy.len != 2) return rd.fail("point has {d} items, not 2", .{xy.len});
        p.* = .{ try coord(rd, xy[0]), try coord(rd, xy[1]) };
    }
    return pts;
}

fn pathRects(
    rd: Reader,
    row: Value,
    name: []const u8,
    pts: []const [2]i64,
    out: *std.ArrayList(Rect),
) Error!void {
    const w = try coord(rd, try rd.field(row, "width"));
    if (@mod(w, 2) != 0) {
        const fmt = "Unsupported: path {s} width {d} is odd; its edges would sit on a half DBU";
        try request.note(rd.arena, rd.diag, fmt, .{ name, w });
        return error.Unsupported;
    }
    assert(pts.len > 0);
    const h = @divExact(w, 2);
    const segments = if (pts.len == 1) 1 else pts.len - 1;
    for (0..segments) |i| {
        const p = pts[i];
        const q = pts[@min(i + 1, pts.len - 1)];
        if (p[0] != q[0] and p[1] != q[1]) {
            const fmt = "Unsupported: path {s} segment ({d}, {d})-({d}, {d}) is not Manhattan";
            try request.note(rd.arena, rd.diag, fmt, .{ name, p[0], p[1], q[0], q[1] });
            return error.Unsupported;
        }
    }
    try out.ensureUnusedCapacity(rd.arena, segments);
    for (0..segments) |i| {
        const p = pts[i];
        const q = pts[@min(i + 1, pts.len - 1)];
        out.appendAssumeCapacity(.{
            .l = @min(p[0], q[0]) - h,
            .b = @min(p[1], q[1]) - h,
            .r = @max(p[0], q[0]) + h,
            .t = @max(p[1], q[1]) + h,
        });
    }
}

fn polygonRects(
    rd: Reader,
    name: []const u8,
    all: []const [2]i64,
    out: *std.ArrayList(Rect),
) Error!void {
    assert(all.len > 0);
    const last = all[all.len - 1];
    const closed = all.len > 1 and all[0][0] == last[0] and all[0][1] == last[1];
    const pts = if (closed) all[0 .. all.len - 1] else all;
    var edges: std.ArrayList(region.Edge) = .empty;
    var area2: i128 = 0;
    for (pts, 0..) |p, i| {
        const q = pts[(i + 1) % pts.len];
        if (p[0] != q[0] and p[1] != q[1]) {
            const fmt = "Unsupported: polygon {s} edge ({d}, {d})-({d}, {d}) is not Manhattan";
            try request.note(rd.arena, rd.diag, fmt, .{ name, p[0], p[1], q[0], q[1] });
            return error.Unsupported;
        }
        area2 += @as(i128, p[0]) * q[1] - @as(i128, q[0]) * p[1];
        if (p[1] == q[1]) continue;
        const w: i32 = if (q[1] < p[1]) 1 else -1;
        try edges.append(rd.arena, .{
            .x = p[0],
            .y0 = @min(p[1], q[1]),
            .y1 = @max(p[1], q[1]),
            .w = w,
            .side = 0,
        });
    }
    if (area2 == 0) return;
    if (area2 < 0) for (edges.items) |*e| {
        e.w = -e.w;
    };
    const r = try region.sweep(rd.arena, edges.items, .@"or");
    try out.appendSlice(rd.arena, try region.fracture(rd.arena, r));
}

/// A path's centreline length or a polygon's longer bbox side.
fn length(rd: Reader, row: Value, kind: []const u8) Error!i64 {
    const pts = try points(rd, row);
    assert(pts.len > 0);
    if (std.mem.eql(u8, kind, "path")) {
        var sum: i64 = 0;
        for (pts[0 .. pts.len - 1], pts[1..]) |p, q| {
            sum += @intCast(@abs(q[0] - p[0]) + @abs(q[1] - p[1]));
        }
        return sum;
    }
    var lo = pts[0];
    var hi = pts[0];
    for (pts) |p| {
        lo = .{ @min(lo[0], p[0]), @min(lo[1], p[1]) };
        hi = .{ @max(hi[0], p[0]), @max(hi[1], p[1]) };
    }
    return @max(hi[0] - lo[0], hi[1] - lo[1]);
}

test "a path's segments extend by half the width; diagonals are refused" {
    var arena_state: std.heap.ArenaAllocator = .init(std.testing.allocator);
    defer arena_state.deinit();
    var diag: request.Diag = .{};
    const rd: Reader = .{ .arena = arena_state.allocator(), .diag = &diag };
    var out: std.ArrayList(Rect) = .empty;
    try rectsOf(rd, try rd.parse(
        \\{"kind": "path", "points": [[0, 0], [10, 0], [10, 20]], "width": 4}
    ), &out);
    try std.testing.expectEqual(Rect{ .l = -2, .b = -2, .r = 12, .t = 2 }, out.items[0]);
    try std.testing.expectEqual(Rect{ .l = 8, .b = -2, .r = 12, .t = 22 }, out.items[1]);
    try std.testing.expectError(error.Unsupported, rectsOf(rd, try rd.parse(
        \\{"kind": "polygon", "name": "p", "points": [[0, 0], [10, 10], [10, 0]]}
    ), &out));
    try std.testing.expectEqualStrings(
        "Unsupported: polygon p edge (0, 0)-(10, 10) is not Manhattan",
        diag.msg,
    );
}
