//! Route kernels of `check.zig`: `star_only`, `signature`, `shield_cover`,
//! each over one or two nets' shapes. Cites: `python/rla/_ref_geometry.py`
//! `_k_star`, `_k_signature`, `_k_shield`; Philis2_0
//! `crates/kernel/analog/src/routing/common_node.rs:90-127` (star: cut the
//! root halo out, no remaining piece may reach two groups),
//! `routing/differential.rs:181-205` (per-layer length / area / via
//! signature, mismatch as percent of the pair's mean), `routing/shield.rs:88-150`
//! (both-sides coverage of the victim's merged runs).
//!
//! Deltas from Philis: area is the exact union per layer (Philis sums
//! rectangles); a path's length is its centreline; shapes are their
//! rectangles (paths per segment, polygons fractured).
//!
//! Contents:
//! - `pub fn star(ctx: Ctx, c: Value, jw: *Stringify) Fail!void`
//! - `pub fn signature(ctx: Ctx, c: Value, jw: *Stringify) Fail!void`
//! - `pub fn shield(ctx: Ctx, c: Value, jw: *Stringify) Fail!void`

const std = @import("std");
const request = @import("request.zig");
const region = @import("region.zig");
const shapes = @import("shapes.zig");
const connect = @import("connect.zig");
const check = @import("check.zig");
const Allocator = std.mem.Allocator;
const assert = std.debug.assert;
const Value = request.Value;
const Rect = region.Rect;
const Stringify = std.json.Stringify;
const Ctx = check.Ctx;
const Result = check.Result;
const Fail = check.Fail;

/// Branches of `net` meet only inside `root` grown by `halo`: with that cut
/// out, no connected piece touches pins of two `groups`. A pin is a box (any
/// layer) or a shape name (that shape's pieces). Value: the groups a piece
/// reaches; unknown when the net has no shapes.
pub fn star(ctx: Ctx, c: Value, jw: *Stringify) Fail!void {
    const arena = ctx.rd.arena;
    const idx = try ctx.select(null, try ctx.rd.stringAt(c, "net"));
    var r: Result = .{};
    if (idx.len == 0) return r.write(jw, "star_only", .unknown, null);
    const h = try check.amount(ctx, c, "halo", null);
    const root = try box(ctx, try ctx.rd.field(c, "root"));
    const groups = try ctx.rd.arrayAt(c, "groups");
    const pins = try readPins(ctx, groups);
    const halo: Rect = .{ .l = root.l - h, .b = root.b - h, .r = root.r + h, .t = root.t + h };
    var rects: std.ArrayList(Rect) = .empty;
    var owner: std.ArrayList(u32) = .empty;
    var layer: std.ArrayList(u32) = .empty;
    for (idx) |i| {
        for (ctx.table.rectsOf(i)) |q| {
            const before = rects.items.len;
            try minus(arena, q, halo, &rects);
            for (before..rects.items.len) |_| {
                try owner.append(arena, i);
                try layer.append(arena, ctx.layer_ids[i]);
            }
        }
    }
    const n = rects.items.len;
    assert(layer.items.len == n);
    const first = try arena.alloc(u32, n);
    const count = try arena.alloc(u32, n);
    for (first, count, 0..) |*f, *k, i| {
        f.* = @intCast(i);
        k.* = 1;
    }
    assert(owner.items.len == n);
    const items: connect.Items = .{
        .layer = layer.items,
        .first = first,
        .count = count,
        .rects = rects.items,
    };
    const comp = try connect.components(arena, items, ctx.meets, .closed);
    const n_comp: usize = if (n == 0) 0 else std.mem.max(u32, comp) + 1;
    const hit = try arena.alloc(bool, n_comp * groups.len);
    @memset(hit, false);
    const names = ctx.table.rows.items(.name);
    for (rects.items, comp, owner.items) |q, k, o| {
        for (pins) |p| {
            const reach = if (p.name) |want|
                std.mem.eql(u8, names[o], want)
            else
                connect.touches(q, p.box, .closed);
            if (reach) hit[k * groups.len + p.group] = true;
        }
    }
    var worst: usize = 0;
    for (0..n_comp) |k| {
        const reached = std.mem.countScalar(bool, hit[k * groups.len ..][0..groups.len], true);
        worst = @max(worst, reached);
        if (reached < 2) continue;
        try r.begin(arena, @floatFromInt(reached));
        var last: ?u32 = null;
        for (owner.items, comp) |o, kk| {
            if (kk != k or last == o) continue;
            try r.name(arena, names[o]);
            last = o;
        }
    }
    try r.write(jw, "star_only", null, @floatFromInt(worst));
}

/// Nets `a` and `b` present the same per-layer signature: centreline length,
/// union area, square-cut count. Measured: the worst of the three
/// `Σ_layer |a − b|` as percent of the pair's mean; satisfied at or below
/// `max_pct` (default 0). Unknown until both nets have shapes.
pub fn signature(ctx: Ctx, c: Value, jw: *Stringify) Fail!void {
    const arena = ctx.rd.arena;
    const nets = [2][]const u8{ try ctx.rd.stringAt(c, "a"), try ctx.rd.stringAt(c, "b") };
    var sides: [2][]Sig = undefined;
    for (nets, &sides) |net, *side| side.* = try signatureOf(ctx, net);
    var r: Result = .{};
    if (sides[0].len == 0 or sides[1].len == 0) {
        try r.write(jw, "signature", .unknown, null);
        return writeSignatures(jw, sides);
    }
    const layers = try unionLayers(arena, sides);
    assert(layers.len >= @max(sides[0].len, sides[1].len));
    var total = [3]i128{ 0, 0, 0 };
    var delta = [3]i128{ 0, 0, 0 };
    for (layers) |l| {
        const a = find(sides[0], l);
        const b = find(sides[1], l);
        for (0..3) |k| {
            total[k] += a[k] + b[k];
            delta[k] += @intCast(@abs(a[k] - b[k]));
        }
    }
    var measured: f64 = 0;
    for (0..3) |k| measured = @max(measured, pct(delta[k], total[k]));
    const rows = ctx.table.rows.slice();
    for (layers) |l| {
        const a = find(sides[0], l);
        const b = find(sides[1], l);
        const present = [2]bool{ has(sides[0], l), has(sides[1], l) };
        if (present[0] == present[1] and std.mem.eql(i128, &a, &b)) continue;
        var value: f64 = 0;
        for (0..3) |k| value = @max(value, pct(@intCast(@abs(a[k] - b[k])), total[k]));
        try r.begin(arena, value);
        for (rows.items(.name), rows.items(.layer), rows.items(.net)) |name, sl, sn| {
            if (!std.mem.eql(u8, sl, l) or sn == null) continue;
            const ours = std.mem.eql(u8, sn.?, nets[0]) or std.mem.eql(u8, sn.?, nets[1]);
            if (ours) try r.name(arena, name);
        }
    }
    const max_pct = if (Reader.fieldOr(c, "max_pct")) |v| try ctx.rd.float(v, "max_pct") else 0;
    try r.write(jw, "signature", if (measured <= max_pct) .satisfied else .violated, measured);
    try writeSignatures(jw, sides);
}

/// The fraction of `victim`'s wire run flanked on both sides by `reference`
/// metal on its layer within `gap`; satisfied at `min_pct` percent (default
/// 100). Runs: rectangles at least 3:1, merged per layer, track and width.
/// Unknown when the victim has no run.
pub fn shield(ctx: Ctx, c: Value, jw: *Stringify) Fail!void {
    const arena = ctx.rd.arena;
    const gap = try check.amount(ctx, c, "gap", null);
    const layers = ctx.table.rows.items(.layer);
    var runs: std.ArrayList(Run) = .empty;
    for (try ctx.select(null, try ctx.rd.stringAt(c, "victim"))) |i| {
        for (ctx.table.rectsOf(i)) |q| {
            const w = q.r - q.l;
            const h = q.t - q.b;
            if (@min(w, h) <= 0 or @max(w, h) < 3 * @min(w, h)) continue;
            const horiz = w > h;
            try runs.append(arena, .{
                .layer = layers[i],
                .horiz = horiz,
                .c0 = if (horiz) q.b else q.l,
                .c1 = if (horiz) q.t else q.r,
                .lo = if (horiz) q.l else q.b,
                .hi = if (horiz) q.r else q.t,
                .i = i,
            });
        }
    }
    assert(gap >= 0);
    std.mem.sortUnstable(Run, runs.items, {}, Run.lessThan);
    var refs: std.ArrayList(Ref) = .empty;
    for (try ctx.select(null, try ctx.rd.stringAt(c, "reference"))) |i| {
        for (ctx.table.rectsOf(i)) |q| try refs.append(arena, .{ .layer = layers[i], .box = q });
    }
    const names = ctx.table.rows.items(.name);
    var r: Result = .{};
    var total: i64 = 0;
    var covered: i64 = 0;
    var spans: [2]std.ArrayList([2]i64) = .{ .empty, .empty };
    var a: usize = 0;
    while (a < runs.items.len) {
        // One merged run: runs[a..b] on one layer, track and width, overlapping along.
        var m = runs.items[a];
        var b = a + 1;
        while (b < runs.items.len) : (b += 1) {
            const next = runs.items[b];
            if (!m.sameTrack(next) or next.lo > m.hi) break;
            m.hi = @max(m.hi, next.hi);
        }
        for (&spans, [2]bool{ true, false }) |*list, below| {
            try sideSpans(arena, list, refs.items, m, gap, below);
        }
        const cov = intersectionLen(spans[0].items, spans[1].items);
        total += m.hi - m.lo;
        covered += cov;
        if (cov < m.hi - m.lo) {
            try r.begin(arena, @as(f64, @floatFromInt(cov)) / @as(f64, @floatFromInt(m.hi - m.lo)));
            try nameRun(arena, &r, names, runs.items[a..b]);
        }
        a = b;
    }
    if (total == 0) return r.write(jw, "shield_cover", .unknown, null);
    const min_pct = if (Reader.fieldOr(c, "min_pct")) |v| try ctx.rd.int(v, "min_pct") else 100;
    const ok = @as(i128, covered) * 100 >= min_pct * @as(i128, total);
    const fraction = @as(f64, @floatFromInt(covered)) / @as(f64, @floatFromInt(total));
    try r.write(jw, "shield_cover", if (ok) .satisfied else .violated, fraction);
}

// ---- private ----

const Reader = request.Reader;

/// A group's pin: `box` when `name` is null, else the named shape.
const Pin = struct { group: u32, box: Rect, name: ?[]const u8 };

/// One net's totals on one layer: centreline length, union area, square cuts.
const Sig = struct { layer: []const u8, v: [3]i128 };

const Ref = struct { layer: []const u8, box: Rect };

/// A victim rectangle as a run: across `c0..c1`, along `lo..hi`, from shape `i`.
const Run = struct {
    layer: []const u8,
    horiz: bool,
    c0: i64,
    c1: i64,
    lo: i64,
    hi: i64,
    i: u32,

    fn sameTrack(a: Run, b: Run) bool {
        const across = a.c0 == b.c0 and a.c1 == b.c1;
        return a.horiz == b.horiz and across and std.mem.eql(u8, a.layer, b.layer);
    }

    /// `_ref`'s tuple order: layer, horiz (false first), c0, c1, lo, hi, i.
    fn lessThan(_: void, a: Run, b: Run) bool {
        switch (std.mem.order(u8, a.layer, b.layer)) {
            .lt => return true,
            .gt => return false,
            .eq => {},
        }
        if (a.horiz != b.horiz) return !a.horiz;
        const ka = [5]i64{ a.c0, a.c1, a.lo, a.hi, a.i };
        const kb = [5]i64{ b.c0, b.c1, b.lo, b.hi, b.i };
        return std.mem.order(i64, &ka, &kb) == .lt;
    }
};

/// Every group's pins, tagged with the group's index.
fn readPins(ctx: Ctx, groups: []const Value) region.Error![]Pin {
    var pins: std.ArrayList(Pin) = .empty;
    for (groups, 0..) |g, gi| {
        for (try ctx.rd.array(g, "group")) |p| {
            const pin: Pin = if (p == .string)
                .{ .group = @intCast(gi), .box = undefined, .name = p.string }
            else
                .{ .group = @intCast(gi), .box = try box(ctx, p), .name = null };
            try pins.append(ctx.rd.arena, pin);
        }
    }
    return pins.items;
}

fn box(ctx: Ctx, v: Value) region.Error!Rect {
    const items = try ctx.rd.array(v, "box");
    if (items.len != 4) return ctx.rd.fail("box has {d} items, not 4", .{items.len});
    var c: [4]i64 = undefined;
    for (items, &c) |item, *slot| slot.* = try shapes.coord(ctx.rd, item);
    return .{ .l = c[0], .b = c[1], .r = c[2], .t = c[3] };
}

/// Appends `a` less `g` (Philis `minus`): `a` itself when they do not
/// overlap, else up to four rectangles.
fn minus(arena: Allocator, a: Rect, g: Rect, out: *std.ArrayList(Rect)) Allocator.Error!void {
    if (a.l >= g.r or g.l >= a.r or a.b >= g.t or g.b >= a.t) return out.append(arena, a);
    const l = @max(a.l, g.l);
    const r = @min(a.r, g.r);
    const parts = [4]Rect{
        .{ .l = a.l, .b = a.b, .r = l, .t = a.t },
        .{ .l = r, .b = a.b, .r = a.r, .t = a.t },
        .{ .l = l, .b = a.b, .r = r, .t = g.b },
        .{ .l = l, .b = g.t, .r = r, .t = a.t },
    };
    for (parts) |p| if (p.r > p.l and p.t > p.b) try out.append(arena, p);
}

/// Net `net`'s signature per layer, layers sorted by name.
fn signatureOf(ctx: Ctx, net: []const u8) Fail![]Sig {
    const arena = ctx.rd.arena;
    const idx = try ctx.select(null, net);
    assert(idx.len <= ctx.table.rows.len);
    const rows = ctx.table.rows.slice();
    const layers = rows.items(.layer);
    std.mem.sort(u32, idx, layers, layerBefore);
    var out: std.ArrayList(Sig) = .empty;
    var rects: std.ArrayList(Rect) = .empty;
    var a: usize = 0;
    while (a < idx.len) {
        var b = a;
        var v = [3]i128{ 0, 0, 0 };
        rects.clearRetainingCapacity();
        while (b < idx.len and std.mem.eql(u8, layers[idx[b]], layers[idx[a]])) : (b += 1) {
            v[0] += rows.items(.length)[idx[b]];
            v[2] += @intFromBool(rows.items(.square)[idx[b]]);
            try rects.appendSlice(arena, ctx.table.rectsOf(idx[b]));
        }
        v[1] = region.area(try region.fromRects(arena, rects.items));
        try out.append(arena, .{ .layer = layers[idx[a]], .v = v });
        a = b;
    }
    return out.items;
}

fn layerBefore(layers: []const []const u8, a: u32, b: u32) bool {
    return std.mem.order(u8, layers[a], layers[b]) == .lt;
}

/// The layers of both sides, sorted and unique.
fn unionLayers(arena: Allocator, sides: [2][]Sig) Allocator.Error![][]const u8 {
    var out: std.ArrayList([]const u8) = .empty;
    for (sides) |side| for (side) |s| try out.append(arena, s.layer);
    std.mem.sortUnstable([]const u8, out.items, {}, stringBefore);
    var n: usize = 0;
    for (out.items) |l| {
        if (n > 0 and std.mem.eql(u8, out.items[n - 1], l)) continue;
        out.items[n] = l;
        n += 1;
    }
    return out.items[0..n];
}

fn stringBefore(_: void, a: []const u8, b: []const u8) bool {
    return std.mem.order(u8, a, b) == .lt;
}

fn find(side: []const Sig, layer: []const u8) [3]i128 {
    for (side) |s| if (std.mem.eql(u8, s.layer, layer)) return s.v;
    return .{ 0, 0, 0 };
}

fn has(side: []const Sig, layer: []const u8) bool {
    for (side) |s| if (std.mem.eql(u8, s.layer, layer)) return true;
    return false;
}

/// `200 · delta / total` (percent of the mean), 0 when the total is 0.
fn pct(delta: i128, total: i128) f64 {
    assert(delta >= 0);
    assert(delta <= total);
    if (total == 0) return 0;
    return @as(f64, @floatFromInt(200 * delta)) / @as(f64, @floatFromInt(total));
}

/// `"signatures": {"a": {layer: [length, area, vias]}, "b": {...}}`.
fn writeSignatures(jw: *Stringify, sides: [2][]Sig) std.Io.Writer.Error!void {
    try jw.objectField("signatures");
    try jw.beginObject();
    for ([2][]const u8{ "a", "b" }, sides) |key, side| {
        try jw.objectField(key);
        try jw.beginObject();
        for (side) |s| {
            try jw.objectField(s.layer);
            try jw.write(s.v);
        }
        try jw.endObject();
    }
    try jw.endObject();
}

/// The stretches of run `m` shadowed by reference metal on one side, within
/// `gap`, clipped to the run, sorted and merged (Philis `shield.rs` `side`).
fn sideSpans(
    arena: Allocator,
    out: *std.ArrayList([2]i64),
    refs: []const Ref,
    m: Run,
    gap: i64,
    below: bool,
) Allocator.Error!void {
    out.clearRetainingCapacity();
    for (refs) |f| {
        assert(f.box.l <= f.box.r);
        if (!std.mem.eql(u8, f.layer, m.layer)) continue;
        const s0 = if (m.horiz) f.box.b else f.box.l;
        const s1 = if (m.horiz) f.box.t else f.box.r;
        const g: ?i64 = if (below)
            (if (s1 <= m.c0) m.c0 - s1 else null)
        else
            (if (s0 >= m.c1) s0 - m.c1 else null);
        if (g == null or g.? > gap) continue;
        const a0 = @max(if (m.horiz) f.box.l else f.box.b, m.lo);
        const a1 = @min(if (m.horiz) f.box.r else f.box.t, m.hi);
        if (a0 < a1) try out.append(arena, .{ a0, a1 });
    }
    std.mem.sortUnstable([2]i64, out.items, {}, spanBefore);
    var n: usize = 0;
    for (out.items) |s| {
        if (n > 0 and s[0] <= out.items[n - 1][1]) {
            out.items[n - 1][1] = @max(out.items[n - 1][1], s[1]);
            continue;
        }
        out.items[n] = s;
        n += 1;
    }
    out.shrinkRetainingCapacity(n);
}

fn spanBefore(_: void, a: [2]i64, b: [2]i64) bool {
    return a[0] < b[0] or (a[0] == b[0] and a[1] < b[1]);
}

/// Total length common to two sorted, disjoint span lists (Philis `intersection_len`).
fn intersectionLen(p: []const [2]i64, q: []const [2]i64) i64 {
    var i: usize = 0;
    var j: usize = 0;
    var len: i64 = 0;
    // Bound: each step advances i or j.
    while (i < p.len and j < q.len) {
        len += @max(0, @min(p[i][1], q[j][1]) - @max(p[i][0], q[j][0]));
        if (p[i][1] < q[j][1]) i += 1 else j += 1;
    }
    assert(len >= 0);
    return len;
}

/// Names the shapes of a merged run, ascending and unique.
fn nameRun(
    arena: Allocator,
    r: *Result,
    names: []const []const u8,
    runs: []const Run,
) Allocator.Error!void {
    const ids = try arena.alloc(u32, runs.len);
    for (ids, runs) |*id, run| id.* = run.i;
    std.mem.sortUnstable(u32, ids, {}, std.sort.asc(u32));
    for (ids, 0..) |id, k| if (k == 0 or ids[k - 1] != id) try r.name(arena, names[id]);
}

test "a shield on both sides over [3, 7] of a 10-long run covers 40%" {
    var arena_state: std.heap.ArenaAllocator = .init(std.testing.allocator);
    defer arena_state.deinit();
    var diag: request.Diag = .{};
    const out = try check.check(arena_state.allocator(),
        \\{"shapes": [
        \\ {"name": "v", "kind": "rect", "layer": "m1", "net": "V", "box": [0, 1000, 10000, 1140]},
        \\ {"name": "lo", "kind": "rect", "layer": "m1", "net": "G",
        \\  "box": [0, 720, 7000, 860]},
        \\ {"name": "hi", "kind": "rect", "layer": "m1", "net": "G",
        \\  "box": [3000, 1280, 10000, 1420]}],
        \\ "checks": [{"kind": "shield_cover", "victim": "V", "reference": "G", "gap": 200}]}
    , &diag);
    try std.testing.expectEqualStrings(
        \\{"results":[{"kind":"shield_cover","status":"violated","offenders":[
    ++
        \\{"shapes":["v"],"value":0.4}],"measured":0.4}]}
    , out);
}
