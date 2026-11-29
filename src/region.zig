//! Manhattan region algebra (ADR-5): rectangles and winding edges → slabs;
//! boolean ops, square-corner offset, fracture and area over slabs; and the
//! `region(json)` entry. Cites: `python/rla/_ref_geometry.py` (the
//! specification; its module doc states the model and the output conventions).
//!
//! A `Region` is its slabs, bottom to top: disjoint, each slab's intervals
//! sorted and maximal, equal touching slabs merged, empty ones dropped. Every
//! operation is exact integer arithmetic; coordinates are bounded by
//! `shapes.limit` (2^61), so sums and products of two never overflow.
//!
//! ponytail: rectilinear only; 45-degree edges are rejected by `shapes.zig`
//! (upgrade path: trapezoid slabs). One active-edge sweep, re-sorted per slab:
//! O(S · A log A) for S slabs and A active edges.
//!
//! Contents:
//! - `pub const Error = error{ OutOfMemory, BadRequest, Overflow, Unsupported }`
//! - `pub const Rect = struct`, `Rect.hull(p: Rect, q: Rect) Rect`
//! - `pub const Edge = struct`, `pub const Event = struct`
//! - `pub const Op = enum`, `Op.apply(op: Op, inside: [2]bool) bool`
//! - `pub const Slab = struct`, `pub const Region = struct`, `Region.empty`,
//!   `Region.intervals(r: Region, s: Slab) []const i64`
//! - `pub fn region(arena: Allocator, text: []const u8, diag: *Diag) Error![]u8`
//! - `pub fn sweep(arena: Allocator, edges: []Edge, op: Op) Allocator.Error!Region`
//! - `pub fn scan(arena: Allocator, out: *std.ArrayList(i64), events: []Event, op: Op)
//!   Allocator.Error!void`
//! - `pub fn rectEdges(arena: Allocator, out: *std.ArrayList(Edge), rects: []const Rect,
//!   side: u1) Allocator.Error!void`
//! - `pub fn fromRects(arena: Allocator, rects: []const Rect) Allocator.Error!Region`
//! - `pub fn slabRects(arena: Allocator, r: Region) Allocator.Error![]Rect`
//! - `pub fn combine(arena: Allocator, a: Region, b: Region, op: Op) Allocator.Error!Region`
//! - `pub fn fracture(arena: Allocator, r: Region) Allocator.Error![]Rect`
//! - `pub fn offset(arena: Allocator, r: Region, d: i64) Allocator.Error!Region`
//! - `pub fn area(r: Region) i128`

const std = @import("std");
const request = @import("request.zig");
const shapes = @import("shapes.zig");
const contour = @import("contour.zig");
const Allocator = std.mem.Allocator;
const assert = std.debug.assert;
const Diag = request.Diag;
const Reader = request.Reader;

/// `BadRequest`: malformed request or unknown op. `Overflow`: a coordinate
/// outside ±2^61. `Unsupported`: a non-Manhattan edge or an odd path width.
pub const Error = error{ OutOfMemory, BadRequest, Overflow, Unsupported };

/// A closed rectangle, `l <= r`, `b <= t`.
pub const Rect = struct {
    l: i64,
    b: i64,
    r: i64,
    t: i64,

    /// The smallest rectangle holding both.
    pub fn hull(p: Rect, q: Rect) Rect {
        return .{
            .l = @min(p.l, q.l),
            .b = @min(p.b, q.b),
            .r = @max(p.r, q.r),
            .t = @max(p.t, q.t),
        };
    }
};

/// A vertical ring edge of operand `side`: winding `w` is +1 where the ring's
/// interior lies to the right of `x` (a left side), −1 on a right side.
pub const Edge = struct { x: i64, y0: i64, y1: i64, w: i32, side: u1 };

/// One winding change at `x` in a slab.
pub const Event = struct { x: i64, w: i32, side: u1 };

/// How two operands' insides combine.
pub const Op = enum {
    @"or",
    @"and",
    andnot,
    xor,

    /// Whether a point inside operand 0 and/or 1 (`inside`) is inside the result.
    pub fn apply(op: Op, inside: [2]bool) bool {
        const a = inside[0];
        const b = inside[1];
        return switch (op) {
            .@"or" => a or b,
            .@"and" => a and b,
            .andnot => a and !b,
            .xor => a != b,
        };
    }
};

/// Rows `y0..y1`; intervals `xs[start..][0..len]`, endpoint pairs.
pub const Slab = struct { y0: i64, y1: i64, start: u32, len: u32 };

/// A region: slabs and their interval endpoints.
pub const Region = struct {
    slabs: []const Slab,
    xs: []const i64,

    pub const empty: Region = .{ .slabs = &.{}, .xs = &.{} };

    /// The interval endpoints of `s`, `[x0, x1, x0, x1, ...]`.
    pub fn intervals(r: Region, s: Slab) []const i64 {
        return r.xs[s.start..][0..s.len];
    }
};

const ops = std.StaticStringMap(Op).initComptime(.{
    .{ "union", .@"or" },       .{ "intersection", .@"and" },
    .{ "difference", .andnot }, .{ "xor", .xor },
});

/// Runs `{op, a, b?, d?, fracture?}`; returns `{polygons, area, rects?}`.
/// On error, `diag.msg` holds `_ref`'s `ValueError` text.
pub fn region(arena: Allocator, text: []const u8, diag: *Diag) Error![]u8 {
    const rd: Reader = .{ .arena = arena, .diag = diag };
    const root = try rd.parse(text);
    const op_name = try rd.stringAt(root, "op");
    const is_offset = std.mem.eql(u8, op_name, "offset");
    const op = ops.get(op_name) orelse if (is_offset) Op.@"or" else {
        try request.note(arena, diag, "BadRequest: op {s}", .{op_name});
        return error.BadRequest;
    };
    var edges: std.ArrayList(Edge) = .empty;
    for ([2][]const u8{ "a", "b" }, [2]u1{ 0, 1 }) |key, side| {
        const rows = if (Reader.fieldOr(root, key)) |v| try rd.array(v, key) else &.{};
        var rects: std.ArrayList(Rect) = .empty;
        for (rows) |row| try shapes.rectsOf(rd, row, &rects);
        try rectEdges(arena, &edges, rects.items, side);
    }
    var result = if (is_offset)
        try sweep(arena, try onlySide(arena, edges.items, 0), .@"or")
    else
        try sweep(arena, edges.items, op);
    if (is_offset) {
        result = try offset(arena, result, try shapes.coord(rd, try rd.field(root, "d")));
    }
    const want_rects = if (Reader.fieldOr(root, "fracture")) |v| v == .bool and v.bool else false;
    assert(result.xs.len % 2 == 0);
    var aw: std.Io.Writer.Allocating = .init(arena);
    write(arena, &aw.writer, result, want_rects) catch |e| switch (e) {
        error.WriteFailed => return error.OutOfMemory,
        error.OutOfMemory => return error.OutOfMemory,
    };
    return aw.written();
}

/// Slabs of the points where `op` of the two operands' windings (> 0) holds.
/// Reorders `edges`.
pub fn sweep(arena: Allocator, edges: []Edge, op: Op) Allocator.Error!Region {
    const ys = try arena.alloc(i64, edges.len * 2);
    for (edges, 0..) |e, i| {
        assert(e.y0 < e.y1);
        ys[2 * i] = e.y0;
        ys[2 * i + 1] = e.y1;
    }
    std.mem.sortUnstable(i64, ys, {}, std.sort.asc(i64));
    const n = dedupe(ys);
    std.mem.sortUnstable(Edge, edges, {}, edgeBelow);
    var active: std.ArrayList(Edge) = .empty;
    var events: std.ArrayList(Event) = .empty;
    var slabs: std.ArrayList(Slab) = .empty;
    var xs: std.ArrayList(i64) = .empty;
    var next: usize = 0;
    for (0..n -| 1) |k| {
        const y0 = ys[k];
        const y1 = ys[k + 1];
        var kept: usize = 0;
        for (active.items) |e| {
            if (e.y1 <= y0) continue;
            active.items[kept] = e;
            kept += 1;
        }
        active.shrinkRetainingCapacity(kept);
        while (next < edges.len and edges[next].y0 <= y0) : (next += 1) {
            try active.append(arena, edges[next]);
        }
        events.clearRetainingCapacity();
        try events.ensureUnusedCapacity(arena, active.items.len);
        for (active.items) |e| events.appendAssumeCapacity(.{ .x = e.x, .w = e.w, .side = e.side });
        const start: u32 = @intCast(xs.items.len);
        try scan(arena, &xs, events.items, op);
        try pushSlab(arena, &slabs, &xs, .{ .y0 = y0, .y1 = y1, .start = start, .len = 0 });
    }
    return .{ .slabs = slabs.items, .xs = xs.items };
}

/// Appends the interval endpoints where `op` of the windings changes.
/// Sorts `events` by x.
pub fn scan(
    arena: Allocator,
    out: *std.ArrayList(i64),
    events: []Event,
    op: Op,
) Allocator.Error!void {
    std.mem.sortUnstable(Event, events, {}, eventLeft);
    var win = [2]i64{ 0, 0 };
    var inside = false;
    var i: usize = 0;
    while (i < events.len) {
        const x = events[i].x;
        while (i < events.len and events[i].x == x) : (i += 1) win[events[i].side] += events[i].w;
        const now = op.apply(.{ win[0] > 0, win[1] > 0 });
        if (now != inside) try out.append(arena, x);
        inside = now;
    }
    assert(!inside);
}

/// Appends both vertical edges of every rectangle with area.
pub fn rectEdges(
    arena: Allocator,
    out: *std.ArrayList(Edge),
    rects: []const Rect,
    side: u1,
) Allocator.Error!void {
    try out.ensureUnusedCapacity(arena, 2 * rects.len);
    for (rects) |q| {
        assert(q.l <= q.r);
        assert(q.b <= q.t);
        if (q.l == q.r or q.b == q.t) continue;
        out.appendAssumeCapacity(.{ .x = q.l, .y0 = q.b, .y1 = q.t, .w = 1, .side = side });
        out.appendAssumeCapacity(.{ .x = q.r, .y0 = q.b, .y1 = q.t, .w = -1, .side = side });
    }
}

/// The union of `rects`.
pub fn fromRects(arena: Allocator, rects: []const Rect) Allocator.Error!Region {
    var edges: std.ArrayList(Edge) = .empty;
    try rectEdges(arena, &edges, rects, 0);
    return sweep(arena, edges.items, .@"or");
}

/// One rectangle per slab interval.
pub fn slabRects(arena: Allocator, r: Region) Allocator.Error![]Rect {
    var out: std.ArrayList(Rect) = .empty;
    try out.ensureUnusedCapacity(arena, r.xs.len / 2);
    for (r.slabs) |s| {
        const xs = r.intervals(s);
        var i: usize = 0;
        while (i < xs.len) : (i += 2) {
            out.appendAssumeCapacity(.{ .l = xs[i], .b = s.y0, .r = xs[i + 1], .t = s.y1 });
        }
    }
    return out.items;
}

/// `a op b`.
pub fn combine(arena: Allocator, a: Region, b: Region, op: Op) Allocator.Error!Region {
    var edges: std.ArrayList(Edge) = .empty;
    try rectEdges(arena, &edges, try slabRects(arena, a), 0);
    try rectEdges(arena, &edges, try slabRects(arena, b), 1);
    return sweep(arena, edges.items, op);
}

/// Rectangles covering `r`: each slab interval, extended up while the next
/// touching slab has the same interval; sorted by `(b, l)`.
pub fn fracture(arena: Allocator, r: Region) Allocator.Error![]Rect {
    var done: std.ArrayList(Rect) = .empty;
    var open: std.ArrayList(Rect) = .empty;
    var next: std.ArrayList(Rect) = .empty;
    var top: i64 = std.math.minInt(i64);
    for (r.slabs) |s| {
        if (s.y0 != top) {
            try done.appendSlice(arena, open.items);
            open.clearRetainingCapacity();
        }
        const xs = r.intervals(s);
        next.clearRetainingCapacity();
        var p: usize = 0;
        var i: usize = 0;
        while (i < xs.len) : (i += 2) {
            while (p < open.items.len and open.items[p].l < xs[i]) : (p += 1) {
                try done.append(arena, open.items[p]);
            }
            var q: Rect = .{ .l = xs[i], .b = s.y0, .r = xs[i + 1], .t = s.y1 };
            if (p < open.items.len and open.items[p].l == xs[i]) {
                if (open.items[p].r == xs[i + 1]) {
                    q.b = open.items[p].b;
                } else {
                    try done.append(arena, open.items[p]);
                }
                p += 1;
            }
            try next.append(arena, q);
        }
        try done.appendSlice(arena, open.items[p..]);
        std.mem.swap(std.ArrayList(Rect), &open, &next);
        top = s.y1;
    }
    try done.appendSlice(arena, open.items);
    assert(done.items.len <= r.xs.len / 2);
    std.mem.sortUnstable(Rect, done.items, {}, rectBelow);
    return done.items;
}

/// `r` grown (`d > 0`) or shrunk (`d < 0`) by `|d|` with square corners
/// (Magic `grow` / `shrink`). Shrink is the complement's growth taken away.
pub fn offset(arena: Allocator, r: Region, d: i64) Allocator.Error!Region {
    if (d == 0 or r.slabs.len == 0) return r;
    if (d > 0) return grow(arena, r, d);
    const e = -d;
    assert(e > 0);
    var lo: i64 = std.math.maxInt(i64);
    var hi: i64 = std.math.minInt(i64);
    for (r.slabs) |s| {
        const xs = r.intervals(s);
        lo = @min(lo, xs[0]);
        hi = @max(hi, xs[xs.len - 1]);
    }
    const frame: Rect = .{
        .l = lo - e - 1,
        .b = r.slabs[0].y0 - e - 1,
        .r = hi + e + 1,
        .t = r.slabs[r.slabs.len - 1].y1 + e + 1,
    };
    const outside = try combine(arena, try fromRects(arena, &.{frame}), r, .andnot);
    return combine(arena, r, try grow(arena, outside, e), .andnot);
}

/// The area of `r`, exact.
pub fn area(r: Region) i128 {
    var sum: i128 = 0;
    for (r.slabs) |s| {
        const xs = r.intervals(s);
        assert(xs.len % 2 == 0);
        var width: i128 = 0;
        var i: usize = 0;
        while (i < xs.len) : (i += 2) width += xs[i + 1] - xs[i];
        sum += width * (s.y1 - s.y0);
    }
    return sum;
}

// ---- private ----

/// `r` grown by `d > 0`: Minkowski sum with a square, the union of its grown rectangles.
fn grow(arena: Allocator, r: Region, d: i64) Allocator.Error!Region {
    assert(d > 0);
    const rects = try slabRects(arena, r);
    for (rects) |*q| q.* = .{ .l = q.l - d, .b = q.b - d, .r = q.r + d, .t = q.t + d };
    return fromRects(arena, rects);
}

fn onlySide(arena: Allocator, edges: []const Edge, side: u1) Allocator.Error![]Edge {
    var out: std.ArrayList(Edge) = .empty;
    for (edges) |e| if (e.side == side) try out.append(arena, e);
    return out.items;
}

/// Sorts-unique `ys` in place; returns the unique count.
fn dedupe(ys: []i64) usize {
    var n: usize = 0;
    for (ys) |y| {
        if (n > 0 and ys[n - 1] == y) continue;
        ys[n] = y;
        n += 1;
    }
    assert(n <= ys.len);
    return n;
}

/// Appends the slab whose intervals end `xs` (from `s.start`), merging it
/// into the previous one when it touches and has the same intervals.
fn pushSlab(
    arena: Allocator,
    slabs: *std.ArrayList(Slab),
    xs: *std.ArrayList(i64),
    s: Slab,
) Allocator.Error!void {
    const len: u32 = @intCast(xs.items.len - s.start);
    assert(len % 2 == 0);
    if (len == 0) return;
    if (slabs.lastPtr()) |prev| {
        const same = std.mem.eql(i64, xs.items[prev.start..][0..prev.len], xs.items[s.start..]);
        if (prev.y1 == s.y0 and same) {
            prev.y1 = s.y1;
            xs.shrinkRetainingCapacity(s.start);
            return;
        }
    }
    try slabs.append(arena, .{ .y0 = s.y0, .y1 = s.y1, .start = s.start, .len = len });
}

fn edgeBelow(_: void, a: Edge, b: Edge) bool {
    return a.y0 < b.y0;
}

fn eventLeft(_: void, a: Event, b: Event) bool {
    return a.x < b.x;
}

fn rectBelow(_: void, a: Rect, b: Rect) bool {
    return a.b < b.b or (a.b == b.b and a.l < b.l);
}

/// `{"polygons": [...], "area": n, "rects"?: [[l, b, r, t], ...]}`.
fn write(
    arena: Allocator,
    w: *std.Io.Writer,
    r: Region,
    want_rects: bool,
) (std.Io.Writer.Error || Allocator.Error)!void {
    var jw: std.json.Stringify = .{ .writer = w };
    try jw.beginObject();
    try jw.objectField("polygons");
    try contour.write(arena, &jw, r);
    try jw.objectField("area");
    try jw.write(area(r));
    if (want_rects) {
        try jw.objectField("rects");
        try jw.beginArray();
        for (try fracture(arena, r)) |q| try jw.write([4]i64{ q.l, q.b, q.r, q.t });
        try jw.endArray();
    }
    try jw.endObject();
}

test "union area counts overlap once; offset shrinks back" {
    var arena_state: std.heap.ArenaAllocator = .init(std.testing.allocator);
    defer arena_state.deinit();
    const arena = arena_state.allocator();
    const two = [_]Rect{
        .{ .l = 0, .b = 0, .r = 10, .t = 10 },
        .{ .l = 5, .b = 0, .r = 15, .t = 10 },
    };
    const u = try fromRects(arena, &two);
    try std.testing.expectEqual(@as(i128, 150), area(u));
    try std.testing.expectEqual(@as(usize, 1), u.slabs.len);
    const grown = try offset(arena, u, 5);
    try std.testing.expectEqual(@as(i128, 25 * 20), area(grown));
    const back = try offset(arena, grown, -5);
    try std.testing.expectEqualSlices(i64, u.xs, back.xs);
    try std.testing.expectEqual(@as(i128, 0), area(try offset(arena, u, -5)));
}
