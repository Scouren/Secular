//! Region → its boundary as polygons with holes, written as JSON.
//! Cites: `python/rla/_ref_geometry.py` `polygons` (the conventions: outer
//! rings counter-clockwise, holes clockwise, no closing or collinear vertex,
//! each ring from its lowest-then-leftmost vertex, corner-touching pieces
//! apart, polygons and holes sorted by start `(y, x)`).
//!
//! Boundary edges come from the slabs (interval ends, and each slab's
//! intervals against the touching slab below); rings follow them with the
//! interior on the left, turning left where two continue. Each hole goes to
//! the smallest outer ring holding a point just below its bottom edge.
//!
//! ponytail: hole assignment tests every outer ring, O(holes · outer edges);
//! a slab-ordered sweep if a layout's holes number in the thousands.
//!
//! Contents:
//! - `pub fn write(arena: Allocator, jw: *std.json.Stringify, r: region.Region)
//!   (std.Io.Writer.Error || Allocator.Error)!void`

const std = @import("std");
const region = @import("region.zig");
const Allocator = std.mem.Allocator;
const assert = std.debug.assert;
const Region = region.Region;

/// A directed boundary edge, interior on its left.
const Dir = struct { x0: i64, y0: i64, x1: i64, y1: i64 };

/// A ring: its vertices are `pts[start..][0..len]`; `area2` is twice its signed area.
const Ring = struct { start: u32, len: u32, area2: i128 };

/// Writes `[[outer, hole, ...], ...]`, each ring `[[x, y], ...]`.
pub fn write(
    arena: Allocator,
    jw: *std.json.Stringify,
    r: Region,
) (std.Io.Writer.Error || Allocator.Error)!void {
    const edges = try boundary(arena, r);
    var pts: std.ArrayList([2]i64) = .empty;
    const rings = try trace(arena, edges, &pts);
    var outers: std.ArrayList(u32) = .empty;
    var holes: std.ArrayList(u32) = .empty;
    for (rings, 0..) |ring, k| {
        assert(ring.area2 != 0);
        try (if (ring.area2 > 0) &outers else &holes).append(arena, @intCast(k));
    }
    const ctx: Order = .{ .rings = rings, .pts = pts.items };
    std.mem.sortUnstable(u32, outers.items, ctx, Order.lessThan);
    std.mem.sortUnstable(u32, holes.items, ctx, Order.lessThan);
    const parent = try arena.alloc(u32, holes.items.len);
    for (holes.items, parent) |h, *p| p.* = owner(rings, pts.items, outers.items, h);
    try jw.beginArray();
    for (outers.items) |o| {
        try jw.beginArray();
        try writeRing(jw, pts.items, rings[o]);
        for (holes.items, parent) |h, p| if (p == o) try writeRing(jw, pts.items, rings[h]);
        try jw.endArray();
    }
    try jw.endArray();
}

// ---- private ----

/// Orders rings by their start vertex, `(y, x)`.
const Order = struct {
    rings: []const Ring,
    pts: []const [2]i64,

    fn lessThan(o: Order, a: u32, b: u32) bool {
        const p = o.pts[o.rings[a].start];
        const q = o.pts[o.rings[b].start];
        return p[1] < q[1] or (p[1] == q[1] and p[0] < q[0]);
    }
};

/// Every boundary edge of `r`.
fn boundary(arena: Allocator, r: Region) Allocator.Error![]Dir {
    var out: std.ArrayList(Dir) = .empty;
    var events: std.ArrayList(region.Event) = .empty;
    var xs: std.ArrayList(i64) = .empty;
    for (r.slabs, 0..) |s, i| {
        const own = r.intervals(s);
        const touching = i > 0 and r.slabs[i - 1].y1 == s.y0;
        const below = if (touching) r.intervals(r.slabs[i - 1]) else &.{};
        // Bottom: here and not below runs east; below and not here runs west.
        for ([2]u1{ 0, 1 }) |flip| {
            events.clearRetainingCapacity();
            try endpoints(arena, &events, own, flip);
            try endpoints(arena, &events, below, 1 - flip);
            xs.clearRetainingCapacity();
            try region.scan(arena, &xs, events.items, .andnot);
            var j: usize = 0;
            while (j < xs.items.len) : (j += 2) {
                const a = xs.items[j];
                const b = xs.items[j + 1];
                try out.append(arena, if (flip == 0)
                    .{ .x0 = a, .y0 = s.y0, .x1 = b, .y1 = s.y0 }
                else
                    .{ .x0 = b, .y0 = s.y0, .x1 = a, .y1 = s.y0 });
            }
        }
        const open_top = i + 1 == r.slabs.len or r.slabs[i + 1].y0 != s.y1;
        var j: usize = 0;
        while (j < own.len) : (j += 2) {
            try out.append(arena, .{ .x0 = own[j], .y0 = s.y1, .x1 = own[j], .y1 = s.y0 });
            try out.append(arena, .{ .x0 = own[j + 1], .y0 = s.y0, .x1 = own[j + 1], .y1 = s.y1 });
            if (!open_top) continue;
            try out.append(arena, .{ .x0 = own[j + 1], .y0 = s.y1, .x1 = own[j], .y1 = s.y1 });
        }
    }
    assert(r.slabs.len == 0 or out.items.len >= 4); // a ring has four edges at least
    return out.items;
}

/// Appends one interval list's endpoints: +1 at a start, −1 at an end.
fn endpoints(
    arena: Allocator,
    events: *std.ArrayList(region.Event),
    xs: []const i64,
    side: u1,
) Allocator.Error!void {
    assert(xs.len % 2 == 0);
    try events.ensureUnusedCapacity(arena, xs.len);
    for (xs, 0..) |x, j| {
        events.appendAssumeCapacity(.{ .x = x, .w = if (j % 2 == 0) 1 else -1, .side = side });
    }
}

/// Follows every edge once into rings; appends their corner vertices to `pts`.
fn trace(arena: Allocator, edges: []const Dir, pts: *std.ArrayList([2]i64)) Allocator.Error![]Ring {
    // Edges by start vertex, for the lookup at each edge's end.
    const by_start = try arena.alloc(u32, edges.len);
    for (by_start, 0..) |*e, i| e.* = @intCast(i);
    std.mem.sortUnstable(u32, by_start, edges, startBefore);
    const used = try arena.alloc(bool, edges.len);
    @memset(used, false);
    var rings: std.ArrayList(Ring) = .empty;
    var dirs: std.ArrayList([2]i64) = .empty;
    var starts: std.ArrayList([2]i64) = .empty;
    for (0..edges.len) |first| {
        if (used[first]) continue;
        dirs.clearRetainingCapacity();
        starts.clearRetainingCapacity();
        var e: u32 = @intCast(first);
        // Bound: each step uses a fresh edge; the walk is a cycle of the pairing.
        while (true) {
            assert(!used[e]);
            used[e] = true;
            const d = direction(edges[e]);
            try dirs.append(arena, d);
            try starts.append(arena, .{ edges[e].x0, edges[e].y0 });
            e = nextEdge(edges, by_start, edges[e], d);
            if (e == first) break;
        }
        try rings.append(arena, try compress(arena, pts, starts.items, dirs.items));
    }
    return rings.items;
}

fn startBefore(edges: []const Dir, a: u32, b: u32) bool {
    const p = edges[a];
    const q = edges[b];
    return p.x0 < q.x0 or (p.x0 == q.x0 and p.y0 < q.y0);
}

fn direction(e: Dir) [2]i64 {
    return .{ std.math.sign(e.x1 - e.x0), std.math.sign(e.y1 - e.y0) };
}

/// The edge leaving `e`'s end: the leftmost turn among those starting there.
fn nextEdge(edges: []const Dir, by_start: []const u32, e: Dir, d: [2]i64) u32 {
    const key = [2]i64{ e.x1, e.y1 };
    var lo: usize = 0;
    var hi: usize = by_start.len;
    while (lo < hi) {
        const mid = (lo + hi) / 2;
        const m = edges[by_start[mid]];
        if (m.x0 < key[0] or (m.x0 == key[0] and m.y0 < key[1])) lo = mid + 1 else hi = mid;
    }
    var best: ?u32 = null;
    var best_turn: i64 = -2;
    var i = lo;
    while (i < by_start.len) : (i += 1) {
        const m = edges[by_start[i]];
        if (m.x0 != key[0] or m.y0 != key[1]) break;
        const n = direction(m);
        const turn = d[0] * n[1] - d[1] * n[0];
        if (turn > best_turn) {
            best_turn = turn;
            best = by_start[i];
        }
    }
    assert(best_turn >= -1);
    return best.?;
}

/// Appends the ring's corners (where the direction changes), rotated to
/// start at the lowest-then-leftmost; returns the ring.
fn compress(
    arena: Allocator,
    pts: *std.ArrayList([2]i64),
    starts: []const [2]i64,
    dirs: []const [2]i64,
) Allocator.Error!Ring {
    assert(starts.len == dirs.len);
    assert(starts.len >= 4);
    var corners: std.ArrayList([2]i64) = .empty;
    for (starts, dirs, 0..) |p, d, k| {
        const prev = dirs[(k + dirs.len - 1) % dirs.len];
        if (d[0] != prev[0] or d[1] != prev[1]) try corners.append(arena, p);
    }
    const c = corners.items;
    var low: usize = 0;
    for (c, 0..) |p, k| {
        if (p[1] < c[low][1] or (p[1] == c[low][1] and p[0] < c[low][0])) low = k;
    }
    const start: u32 = @intCast(pts.items.len);
    try pts.appendSlice(arena, c[low..]);
    try pts.appendSlice(arena, c[0..low]);
    const ring = pts.items[start..];
    var area2: i128 = 0;
    for (ring, 0..) |p, k| {
        const q = ring[(k + 1) % ring.len];
        area2 += @as(i128, p[0]) * q[1] - @as(i128, q[0]) * p[1];
    }
    return .{ .start = start, .len = @intCast(ring.len), .area2 = area2 };
}

/// The smallest outer ring holding the point just below hole `h`'s bottom edge.
fn owner(rings: []const Ring, pts: []const [2]i64, outers: []const u32, h: u32) u32 {
    const ring = pts[rings[h].start..][0..rings[h].len];
    const v0 = ring[0];
    const last = ring[ring.len - 1];
    assert(last[1] == v0[1]);
    assert(last[0] > v0[0]);
    // Doubled coordinates: never on an edge.
    const px: i128 = @as(i128, v0[0]) + last[0];
    const py: i128 = 2 * @as(i128, v0[1]) - 1;
    var best: ?u32 = null;
    for (outers) |o| {
        if (!contains(pts[rings[o].start..][0..rings[o].len], px, py)) continue;
        if (best == null or rings[o].area2 < rings[best.?].area2) best = o;
    }
    return best.?;
}

fn contains(ring: []const [2]i64, px: i128, py: i128) bool {
    var crossings: u32 = 0;
    for (ring, 0..) |p, k| {
        const q = ring[(k + 1) % ring.len];
        if (p[0] != q[0]) continue;
        const y_lo = 2 * @as(i128, @min(p[1], q[1]));
        const y_hi = 2 * @as(i128, @max(p[1], q[1]));
        if (2 * @as(i128, p[0]) > px and y_lo < py and py < y_hi) crossings += 1;
    }
    return crossings % 2 == 1;
}

fn writeRing(jw: *std.json.Stringify, pts: []const [2]i64, ring: Ring) std.Io.Writer.Error!void {
    try jw.beginArray();
    for (pts[ring.start..][0..ring.len]) |p| try jw.write(p);
    try jw.endArray();
}

test "an annulus is one polygon: a CCW outer and a CW hole" {
    var arena_state: std.heap.ArenaAllocator = .init(std.testing.allocator);
    defer arena_state.deinit();
    const arena = arena_state.allocator();
    const outer = try region.fromRects(arena, &.{.{ .l = 0, .b = 0, .r = 30, .t = 30 }});
    const hole = try region.fromRects(arena, &.{.{ .l = 10, .b = 10, .r = 20, .t = 20 }});
    const ring = try region.combine(arena, outer, hole, .andnot);
    var aw: std.Io.Writer.Allocating = .init(arena);
    var jw: std.json.Stringify = .{ .writer = &aw.writer };
    try write(arena, &jw, ring);
    try std.testing.expectEqualStrings(
        "[[[[0,0],[30,0],[30,30],[0,30]],[[10,10],[10,20],[20,20],[20,10]]]]",
        aw.written(),
    );
}
