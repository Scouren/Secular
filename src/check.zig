//! Rule kernels over flat shape rows (plan 12 §4, `check.zig`): JSON
//! `{shapes, connects?, checks}` → `{results}`, one result per check:
//! `{kind, status, offenders: [{shapes, value}], measured}`. This file holds
//! the request loop and the layer kernels `spacing`, `width`, `enclosure`;
//! `check_route.zig` holds the route kernels `star_only`, `signature`,
//! `shield_cover`. Cites: `python/rla/_ref_geometry.py` `check` and `_k_*`.
//!
//! Status is `satisfied`, `violated`, or `unknown` when the inputs a rule
//! needs are absent (no shapes on the net, no wire): never `satisfied` then.
//! Distances are exact Euclidean between rectangles (squared, in integers);
//! enclosure and width use square-corner (Chebyshev) offsets, as Magic.
//!
//! Contents:
//! - `pub const Status = enum`, `pub const Ctx = struct`, `Ctx.select(ctx: Ctx, layer: ?[]const u8,
//!   net: ?[]const u8) Allocator.Error![]u32`
//! - `pub const Result = struct`, `Result.begin`, `Result.name`, `Result.worst`, `Result.write`
//! - `pub const Fail = region.Error || std.Io.Writer.Error`
//! - `pub fn check(arena: Allocator, text: []const u8, diag: *Diag) region.Error![]u8`
//! - `pub fn amount(ctx: Ctx, c: Value, key: []const u8, default: ?i64) region.Error!i64`

const std = @import("std");
const request = @import("request.zig");
const region = @import("region.zig");
const shapes = @import("shapes.zig");
const connect = @import("connect.zig");
const route = @import("check_route.zig");
const Allocator = std.mem.Allocator;
const assert = std.debug.assert;
const Diag = request.Diag;
const Value = request.Value;
const Reader = request.Reader;
const Rect = region.Rect;
const Stringify = std.json.Stringify;

/// A rule's outcome. `unknown`: an input the rule needs is missing.
pub const Status = enum { satisfied, violated, unknown };

/// Every kernel's error set: the request's, and the output writer's.
pub const Fail = region.Error || std.Io.Writer.Error;

/// The request's shapes, their layer ids, and which layers conduct.
pub const Ctx = struct {
    rd: Reader,
    table: shapes.Table,
    layer_ids: []const u32,
    meets: connect.Meets,

    /// Shapes on `layer` (any when null) and `net` (any when null), in input order.
    pub fn select(ctx: Ctx, layer: ?[]const u8, net: ?[]const u8) Allocator.Error![]u32 {
        const rows = ctx.table.rows.slice();
        var out: std.ArrayList(u32) = .empty;
        for (rows.items(.layer), rows.items(.net), 0..) |l, n, i| {
            if (layer) |want| if (!std.mem.eql(u8, l, want)) continue;
            if (net) |want| if (n == null or !std.mem.eql(u8, n.?, want)) continue;
            try out.append(ctx.rd.arena, @intCast(i));
        }
        return out.items;
    }
};

/// Offenders under construction: offender `k`'s shape names are
/// `names[offenders[k].start..][0..offenders[k].len]`.
pub const Result = struct {
    names: std.ArrayList([]const u8) = .empty,
    offenders: std.ArrayList(Offender) = .empty,

    const Offender = struct { start: u32, len: u32, value: f64 };

    /// Starts an offender measuring `value`.
    pub fn begin(r: *Result, arena: Allocator, value: f64) Allocator.Error!void {
        const start: u32 = @intCast(r.names.items.len);
        try r.offenders.append(arena, .{ .start = start, .len = 0, .value = value });
    }

    /// Adds a shape name to the last offender.
    pub fn name(r: *Result, arena: Allocator, n: []const u8) Allocator.Error!void {
        assert(r.offenders.items.len > 0);
        try r.names.append(arena, n);
        r.offenders.lastPtr().?.len += 1;
    }

    /// The least offender value, or null when there is none.
    pub fn worst(r: Result) ?f64 {
        var w: ?f64 = null;
        for (r.offenders.items) |o| w = if (w) |v| @min(v, o.value) else o.value;
        return w;
    }

    /// Writes the result's fields into an open object; the caller closes it.
    /// `status` null: violated when there are offenders, else satisfied.
    pub fn write(
        r: Result,
        jw: *Stringify,
        kind: []const u8,
        status: ?Status,
        measured: ?f64,
    ) std.Io.Writer.Error!void {
        const found: Status = if (r.offenders.items.len > 0) .violated else .satisfied;
        const s = status orelse found;
        assert(s != .satisfied or r.offenders.items.len == 0 or measured != null);
        try jw.objectField("kind");
        try jw.write(kind);
        try jw.objectField("status");
        try jw.write(@tagName(s));
        try jw.objectField("offenders");
        try jw.beginArray();
        for (r.offenders.items) |o| {
            try jw.beginObject();
            try jw.objectField("shapes");
            try jw.write(r.names.items[o.start..][0..o.len]);
            try jw.objectField("value");
            try jw.write(o.value);
            try jw.endObject();
        }
        try jw.endArray();
        try jw.objectField("measured");
        try jw.write(measured);
    }
};

const Kernel = *const fn (ctx: Ctx, c: Value, jw: *Stringify) Fail!void;

const kernels = std.StaticStringMap(Kernel).initComptime(.{
    .{ "spacing", &spacing },
    .{ "width", &width },
    .{ "enclosure", &enclosure },
    .{ "star_only", &route.star },
    .{ "signature", &route.signature },
    .{ "shield_cover", &route.shield },
});

/// A check's min, halo or gap is at most 2^40 (width doubles coordinates).
const amount_max: i64 = 1 << 40;

/// Runs every check of the request; returns `{"results": [...]}`.
/// On error, `diag.msg` holds `_ref`'s `ValueError` text.
pub fn check(arena: Allocator, text: []const u8, diag: *Diag) region.Error![]u8 {
    const rd: Reader = .{ .arena = arena, .diag = diag };
    const root = try rd.parse(text);
    const table = try shapes.read(rd, try rd.arrayAt(root, "shapes"));
    var layers: connect.Layers = .empty;
    const ids = try connect.layerIds(arena, &layers, table.rows.items(.layer));
    const m = try connect.meets(rd, &layers, root);
    const ctx: Ctx = .{ .rd = rd, .table = table, .layer_ids = ids, .meets = m };
    var aw: std.Io.Writer.Allocating = .init(arena);
    var jw: Stringify = .{ .writer = &aw.writer };
    run(ctx, try rd.arrayAt(root, "checks"), &jw) catch |e| switch (e) {
        error.WriteFailed => return error.OutOfMemory,
        else => |other| return other,
    };
    return aw.written();
}

/// Reads `c[key]` (or `default` when absent and given) as an integer in `[0, 2^40]`.
pub fn amount(ctx: Ctx, c: Value, key: []const u8, default: ?i64) region.Error!i64 {
    const field = Reader.fieldOr(c, key);
    const v: i128 = if (field == null and default != null) default.? else try ctx.rd.intAt(c, key);
    if (v < 0 or v > amount_max) {
        const fmt = "BadRequest: {s} {d} is outside 0..2^40";
        try request.note(ctx.rd.arena, ctx.rd.diag, fmt, .{ key, v });
        return error.BadRequest;
    }
    return @intCast(v);
}

// ---- private ----

fn run(ctx: Ctx, checks: []const Value, jw: *Stringify) Fail!void {
    try jw.beginObject();
    try jw.objectField("results");
    try jw.beginArray();
    for (checks) |c| {
        const kind = try ctx.rd.stringAt(c, "kind");
        const kernel = kernels.get(kind) orelse {
            try request.note(ctx.rd.arena, ctx.rd.diag, "BadRequest: check kind {s}", .{kind});
            return error.BadRequest;
        };
        try jw.beginObject();
        try kernel(ctx, c, jw);
        try jw.endObject();
    }
    try jw.endArray();
    try jw.endObject();
}

/// A shape on the kernel's layer, with its bounding box.
const Boxed = struct { i: u32, box: Rect };

/// A pair closer than allowed, `i < j`, squared distance `d2`.
const Pair = struct { i: u32, j: u32, d2: i128 };

/// Pairs on `layer` closer than `min`: `between = "all"` flags `0 < d < min`;
/// `"nets"` exempts same-net pairs and flags contact only between two labels.
fn spacing(ctx: Ctx, c: Value, jw: *Stringify) Fail!void {
    const arena = ctx.rd.arena;
    const min = try amount(ctx, c, "min", null);
    const mode_value = Reader.fieldOr(c, "between") orelse Value{ .string = "nets" };
    const mode = try ctx.rd.string(mode_value, "between");
    const all = std.mem.eql(u8, mode, "all");
    if (!all and !std.mem.eql(u8, mode, "nets")) {
        try request.note(arena, ctx.rd.diag, "BadRequest: between {s}", .{mode});
        return error.BadRequest;
    }
    assert(min >= 0);
    const boxed = try boxes(ctx, try ctx.select(try ctx.rd.stringAt(c, "layer"), null));
    std.mem.sortUnstable(Boxed, boxed, {}, boxLeft);
    const nets = ctx.table.rows.items(.net);
    const min2 = @as(i128, min) * min;
    // Contact (gap 0) stays a candidate even at min 0: two labels touching is a short.
    const reach = @max(min, 1);
    var pairs: std.ArrayList(Pair) = .empty;
    var active: std.ArrayList(Boxed) = .empty;
    for (boxed) |cur| {
        var kept: usize = 0;
        for (active.items) |a| {
            if (cur.box.l - a.box.r >= reach) continue;
            active.items[kept] = a;
            kept += 1;
            if (gap2(a.box, cur.box) >= @max(min2, 1)) continue;
            const d2 = minGap2(ctx.table.rectsOf(a.i), ctx.table.rectsOf(cur.i));
            const ni = nets[a.i];
            const nj = nets[cur.i];
            const same = ni != null and nj != null and std.mem.eql(u8, ni.?, nj.?);
            const apart = ni != null and nj != null and !same;
            const bad = if (all)
                d2 > 0 and d2 < min2
            else
                !same and ((d2 > 0 and d2 < min2) or (d2 == 0 and apart));
            if (!bad) continue;
            try pairs.append(arena, .{ .i = @min(a.i, cur.i), .j = @max(a.i, cur.i), .d2 = d2 });
        }
        active.shrinkRetainingCapacity(kept);
        try active.append(arena, cur);
    }
    std.mem.sortUnstable(Pair, pairs.items, {}, pairBefore);
    const names = ctx.table.rows.items(.name);
    var r: Result = .{};
    for (pairs.items) |p| {
        try r.begin(arena, @sqrt(@as(f64, @floatFromInt(p.d2))));
        try r.name(arena, names[p.i]);
        try r.name(arena, names[p.j]);
    }
    try r.write(jw, "spacing", null, r.worst());
}

/// Material of `layer` (and `net`) not covered by any `min × min` square
/// inside it: the region less its opening, in doubled coordinates so that
/// an opening by `min − 1` half-units removes exactly the widths below `min`.
fn width(ctx: Ctx, c: Value, jw: *Stringify) Fail!void {
    const arena = ctx.rd.arena;
    const net_value = Reader.fieldOr(c, "net") orelse Value.null;
    const net = if (net_value == .null) null else try ctx.rd.string(net_value, "net");
    const idx = try ctx.select(try ctx.rd.stringAt(c, "layer"), net);
    var doubled: std.ArrayList(Rect) = .empty;
    for (idx) |i| {
        for (ctx.table.rectsOf(i)) |q| {
            try doubled.append(arena, .{ .l = 2 * q.l, .b = 2 * q.b, .r = 2 * q.r, .t = 2 * q.t });
        }
    }
    const s = try amount(ctx, c, "min", null) - 1;
    assert(s >= -1);
    var r: Result = .{};
    if (s > 0) {
        const all = try region.fromRects(arena, doubled.items);
        const opened = try region.offset(arena, try region.offset(arena, all, -s), s);
        const names = ctx.table.rows.items(.name);
        for (try region.fracture(arena, try region.combine(arena, all, opened, .andnot))) |v| {
            const side = @min(v.r - v.l, v.t - v.b);
            try r.begin(arena, @as(f64, @floatFromInt(side)) / 2);
            for (idx) |i| {
                for (ctx.table.rectsOf(i)) |q| {
                    const q2: Rect = .{ .l = 2 * q.l, .b = 2 * q.b, .r = 2 * q.r, .t = 2 * q.t };
                    if (!connect.touches(v, q2, .open)) continue;
                    try r.name(arena, names[i]);
                    break;
                }
            }
        }
    }
    try r.write(jw, "width", null, r.worst());
}

/// Every `inner` shape grown by `min` lies inside the `outer` layer's region;
/// an offender's value is the largest enclosure below `min` that fits, −1
/// when the shape leaves `outer`.
fn enclosure(ctx: Ctx, c: Value, jw: *Stringify) Fail!void {
    const arena = ctx.rd.arena;
    const min = try amount(ctx, c, "min", null);
    var outer_rects: std.ArrayList(Rect) = .empty;
    for (try ctx.select(try ctx.rd.stringAt(c, "outer"), null)) |i| {
        try outer_rects.appendSlice(arena, ctx.table.rectsOf(i));
    }
    const outer = try region.slabRects(arena, try region.fromRects(arena, outer_rects.items));
    assert(min >= 0);
    const names = ctx.table.rows.items(.name);
    var r: Result = .{};
    for (try ctx.select(try ctx.rd.stringAt(c, "inner"), null)) |i| {
        const inner = try region.fromRects(arena, ctx.table.rectsOf(i));
        if (inner.slabs.len == 0) continue;
        // Only `outer` near the shape can hold it: clip to the grown bbox.
        const near = try clipped(arena, outer, bounds(inner, min));
        if (try within(arena, inner, min, near)) continue;
        var lo: i64 = -1;
        var hi: i64 = min - 1;
        // Bound: the range [lo, hi] halves every step.
        while (lo < hi) {
            const mid = lo + @divFloor(hi - lo + 1, 2);
            if (try within(arena, inner, mid, near)) lo = mid else hi = mid - 1;
        }
        try r.begin(arena, @floatFromInt(lo));
        try r.name(arena, names[i]);
    }
    try r.write(jw, "enclosure", null, r.worst());
}

fn boxes(ctx: Ctx, idx: []const u32) Allocator.Error![]Boxed {
    var out: std.ArrayList(Boxed) = .empty;
    for (idx) |i| {
        const rs = ctx.table.rectsOf(i);
        if (rs.len == 0) continue;
        var b = rs[0];
        for (rs[1..]) |q| b = b.hull(q);
        try out.append(ctx.rd.arena, .{ .i = i, .box = b });
    }
    return out.items;
}

fn boxLeft(_: void, a: Boxed, b: Boxed) bool {
    return a.box.l < b.box.l or (a.box.l == b.box.l and a.i < b.i);
}

fn pairBefore(_: void, a: Pair, b: Pair) bool {
    return a.i < b.i or (a.i == b.i and a.j < b.j);
}

/// Squared Euclidean gap between two rectangles (0 when they touch).
fn gap2(p: Rect, q: Rect) i128 {
    const dx: i128 = @max(0, q.l - p.r, p.l - q.r);
    const dy: i128 = @max(0, q.b - p.t, p.b - q.t);
    return dx * dx + dy * dy;
}

fn minGap2(ps: []const Rect, qs: []const Rect) i128 {
    assert(ps.len > 0);
    assert(qs.len > 0);
    var best: i128 = std.math.maxInt(i128);
    for (ps) |p| {
        for (qs) |q| best = @min(best, gap2(p, q));
    }
    return best;
}

/// The bbox of `r` grown by `d`.
fn bounds(r: region.Region, d: i64) Rect {
    assert(r.slabs.len > 0);
    const first = r.slabs[0];
    var b: Rect = .{ .l = r.xs[first.start], .b = first.y0, .r = r.xs[first.start], .t = first.y1 };
    for (r.slabs) |s| {
        const xs = r.intervals(s);
        b = b.hull(.{ .l = xs[0], .b = s.y0, .r = xs[xs.len - 1], .t = s.y1 });
    }
    return .{ .l = b.l - d, .b = b.b - d, .r = b.r + d, .t = b.t + d };
}

/// The region of the rectangles touching `window`.
fn clipped(arena: Allocator, rects: []const Rect, window: Rect) Allocator.Error!region.Region {
    var near: std.ArrayList(Rect) = .empty;
    // ponytail: a scan per inner shape, O(inner · outer); a sweep if via counts grow large.
    for (rects) |q| if (connect.touches(q, window, .closed)) try near.append(arena, q);
    return region.fromRects(arena, near.items);
}

/// Whether `inner` grown by `e` lies inside `outer`.
fn within(
    arena: Allocator,
    inner: region.Region,
    e: i64,
    outer: region.Region,
) Allocator.Error!bool {
    const grown = try region.offset(arena, inner, e);
    return (try region.combine(arena, grown, outer, .andnot)).slabs.len == 0;
}

test "spacing flags two nets closer than min, and only them" {
    var arena_state: std.heap.ArenaAllocator = .init(std.testing.allocator);
    defer arena_state.deinit();
    var diag: Diag = .{};
    const out = try check(arena_state.allocator(),
        \\{"shapes": [
        \\ {"name": "a", "kind": "rect", "layer": "m1", "net": "A", "box": [0, 0, 10, 10]},
        \\ {"name": "b", "kind": "rect", "layer": "m1", "net": "B", "box": [13, 14, 20, 20]},
        \\ {"name": "c", "kind": "rect", "layer": "m1", "net": "A", "box": [11, 0, 12, 10]}],
        \\ "checks": [{"kind": "spacing", "layer": "m1", "min": 6}]}
    , &diag);
    try std.testing.expectEqualStrings(
        \\{"results":[{"kind":"spacing","status":"violated","offenders":[
    ++
        \\{"shapes":["a","b"],"value":5},{"shapes":["b","c"],"value":4.123105625617661}],
    ++
        \\"measured":4.123105625617661}]}
    , out);
}
