//! Connectivity (ADR-4, ADR-6): flat shape rows + layer connections →
//! connected components, their labelled nets, and basic ERC (shorts, opens,
//! floating gates). Cites: `python/rla/_ref_geometry.py` `connect`,
//! `components`, `pairs`; upstream `libs/layir/src/connectivity.rs:12-44`
//! (bbox overlap over elements only; here every shape conducts, ports too,
//! and contact is exact).
//!
//! Two shapes conduct when their layers meet (the same layer; `[a, b, null]`
//! joins a-b; `[a, b, via]` joins a-via and via-b) and their rectangles
//! touch: closed sets by default (overlap, edge or corner contact, as an
//! upstream rect intersection), open sets with `"touch": false`.
//! Broad phase: one sort by bbox left edge, then a sweep per meeting layer
//! pair; narrow phase: exact integer rectangle tests.
//!
//! Contents:
//! - `pub const Touch = enum`
//! - `pub const Items = struct`, `pub const Meets = struct`, `Meets.get(m: Meets, a: u32,
//!   b: u32) bool`
//! - `pub fn connect(arena: Allocator, text: []const u8, diag: *Diag) region.Error![]u8`
//! - `pub fn layerIds(arena: Allocator, layers: *Layers, names: []const []const u8)
//!   Allocator.Error![]u32`
//! - `pub fn meets(rd: Reader, layers: *Layers, root: Value) region.Error!Meets`
//! - `pub fn components(arena: Allocator, items: Items, m: Meets, touch: Touch)
//!   Allocator.Error![]u32`
//! - `pub fn touches(p: Rect, q: Rect, touch: Touch) bool`
//! - `pub const Layers` (layer name → id)

const std = @import("std");
const request = @import("request.zig");
const region = @import("region.zig");
const shapes = @import("shapes.zig");
const Allocator = std.mem.Allocator;
const assert = std.debug.assert;
const Diag = request.Diag;
const Value = request.Value;
const Reader = request.Reader;
const Rect = region.Rect;

/// Layer name → id (its index).
pub const Layers = std.StringArrayHashMapUnmanaged(void);

/// `closed`: contact at an edge or corner counts. `open`: only overlap with area.
pub const Touch = enum { closed, open };

/// Conductors: item `i` is on `layer[i]`, its rectangles `rects[first[i]..][0..count[i]]`.
pub const Items = struct {
    layer: []const u32,
    first: []const u32,
    count: []const u32,
    rects: []const Rect,
};

/// Which layer pairs conduct, an `n × n` symmetric matrix with a true diagonal.
pub const Meets = struct {
    n: u32,
    bits: []const bool,

    /// Whether layers `a` and `b` conduct where they touch.
    pub fn get(m: Meets, a: u32, b: u32) bool {
        assert(a < m.n);
        assert(b < m.n);
        return m.bits[a * m.n + b];
    }
};

/// Runs `{shapes, connects?, touch?, gates?}`; returns
/// `{components, nets, shorts, opens, floating}`.
pub fn connect(arena: Allocator, text: []const u8, diag: *Diag) region.Error![]u8 {
    const rd: Reader = .{ .arena = arena, .diag = diag };
    const root = try rd.parse(text);
    const table = try shapes.read(rd, try rd.arrayAt(root, "shapes"));
    var layers: Layers = .empty;
    const rows = table.rows.slice();
    const ids = try layerIds(arena, &layers, rows.items(.layer));
    const m = try meets(rd, &layers, root);
    const touch_value = Reader.fieldOr(root, "touch") orelse Value{ .bool = true };
    const touch: Touch = if (touch_value == .bool and !touch_value.bool) .open else .closed;
    const items: Items = .{
        .layer = ids,
        .first = rows.items(.first),
        .count = rows.items(.count),
        .rects = table.rects,
    };
    const comp = try components(arena, items, m, touch);
    assert(comp.len == rows.len);
    var gates: std.ArrayList([]const u8) = .empty;
    if (Reader.fieldOr(root, "gates")) |v| {
        for (try rd.array(v, "gates")) |g| try gates.append(arena, try rd.string(g, "gate"));
    }
    var aw: std.Io.Writer.Allocating = .init(arena);
    const out: Out = .{ .rows = rows, .comp = comp, .gates = gates.items };
    out.write(arena, &aw.writer) catch return error.OutOfMemory;
    return aw.written();
}

/// The id of every name, interning new ones.
pub fn layerIds(
    arena: Allocator,
    layers: *Layers,
    names: []const []const u8,
) Allocator.Error![]u32 {
    const ids = try arena.alloc(u32, names.len);
    for (names, ids) |name, *id| {
        const gop = try layers.getOrPut(arena, name);
        id.* = @intCast(gop.index);
    }
    return ids;
}

/// The matrix of `root.connects` over every layer named so far or there.
pub fn meets(rd: Reader, layers: *Layers, root: Value) region.Error!Meets {
    const rows = if (Reader.fieldOr(root, "connects")) |v| try rd.array(v, "connects") else &.{};
    var joins: std.ArrayList([2]u32) = .empty;
    for (rows) |row| {
        const items = try rd.array(row, "connect");
        if (items.len != 3) return rd.fail("connect has {d} items, not 3", .{items.len});
        var id: [3]u32 = undefined;
        for (items[0..2], id[0..2]) |item, *slot| {
            slot.* = @intCast((try layers.getOrPut(rd.arena, try rd.string(item, "layer"))).index);
        }
        if (items[2] == .null) {
            try joins.append(rd.arena, .{ id[0], id[1] });
            continue;
        }
        id[2] = @intCast((try layers.getOrPut(rd.arena, try rd.string(items[2], "via"))).index);
        try joins.append(rd.arena, .{ id[0], id[2] });
        try joins.append(rd.arena, .{ id[2], id[1] });
    }
    const n: u32 = @intCast(layers.count());
    assert(joins.items.len <= 2 * rows.len);
    const bits = try rd.arena.alloc(bool, @as(usize, n) * n);
    @memset(bits, false);
    for (0..n) |i| bits[i * n + i] = true;
    for (joins.items) |j| {
        bits[j[0] * n + j[1]] = true;
        bits[j[1] * n + j[0]] = true;
    }
    return .{ .n = n, .bits = bits };
}

/// The component of every item: components are numbered in the order of
/// their first item.
pub fn components(arena: Allocator, items: Items, m: Meets, touch: Touch) Allocator.Error![]u32 {
    const n = items.layer.len;
    assert(items.first.len == n);
    assert(items.count.len == n);
    const box = try arena.alloc(Rect, n);
    var order: std.ArrayList(u32) = .empty;
    for (0..n) |i| {
        const rs = items.rects[items.first[i]..][0..items.count[i]];
        if (rs.len == 0) continue;
        box[i] = rs[0];
        for (rs[1..]) |q| box[i] = box[i].hull(q);
        try order.append(arena, @intCast(i));
    }
    std.mem.sortUnstable(u32, order.items, box, leftOf);
    const parent = try arena.alloc(u32, n);
    for (parent, 0..) |*p, i| p.* = @intCast(i);
    const sweep: Sweep = .{ .items = items, .box = box, .order = order.items, .touch = touch };
    var active: std.ArrayList(u32) = .empty;
    for (0..m.n) |a| {
        for (a..m.n) |b| {
            if (!m.get(@intCast(a), @intCast(b))) continue;
            try sweep.pair(arena, &active, .{ @intCast(a), @intCast(b) }, parent);
        }
    }
    const comp = try arena.alloc(u32, n);
    var next: u32 = 0;
    for (0..n) |i| {
        const r = find(parent, @intCast(i));
        assert(r <= i);
        if (r == i) {
            comp[i] = next;
            next += 1;
        } else {
            comp[i] = comp[r];
        }
    }
    return comp;
}

/// Whether two rectangles touch under `touch`.
pub fn touches(p: Rect, q: Rect, touch: Touch) bool {
    return switch (touch) {
        .closed => p.l <= q.r and q.l <= p.r and p.b <= q.t and q.b <= p.t,
        .open => p.l < q.r and q.l < p.r and p.b < q.t and q.b < p.t,
    };
}

// ---- private ----

/// The sort-and-sweep broad phase over items in bbox-left order.
const Sweep = struct {
    items: Items,
    box: []const Rect,
    order: []const u32,
    touch: Touch,

    /// Joins every touching pair on layers `{ab[0], ab[1]}` (both on `ab[0]` when equal).
    fn pair(
        s: Sweep,
        arena: Allocator,
        active: *std.ArrayList(u32),
        ab: [2]u32,
        parent: []u32,
    ) Allocator.Error!void {
        assert(parent.len == s.items.layer.len);
        active.clearRetainingCapacity();
        for (s.order) |i| {
            const layer = s.items.layer[i];
            if (layer != ab[0] and layer != ab[1]) continue;
            const cur = s.box[i];
            var kept: usize = 0;
            for (active.items) |k| {
                const gone = if (s.touch == .closed) s.box[k].r < cur.l else s.box[k].r <= cur.l;
                if (gone) continue;
                active.items[kept] = k;
                kept += 1;
                if (ab[0] != ab[1] and s.items.layer[k] == layer) continue;
                if (!touches(s.box[k], cur, s.touch) or !s.narrow(k, i)) continue;
                unite(parent, k, i);
            }
            active.shrinkRetainingCapacity(kept);
            try active.append(arena, i);
        }
    }

    fn narrow(s: Sweep, a: u32, b: u32) bool {
        const it = s.items;
        for (it.rects[it.first[a]..][0..it.count[a]]) |p| {
            for (it.rects[it.first[b]..][0..it.count[b]]) |q| {
                if (touches(p, q, s.touch)) return true;
            }
        }
        return false;
    }
};

fn leftOf(box: []const Rect, a: u32, b: u32) bool {
    return box[a].l < box[b].l or (box[a].l == box[b].l and a < b);
}

fn find(parent: []u32, start: u32) u32 {
    var i = start;
    // Bound: path halving; the chain shortens on every step.
    while (parent[i] != i) {
        parent[i] = parent[parent[i]];
        i = parent[i];
    }
    return i;
}

/// Joins the sets of `a` and `b`; the smaller index stays the root.
fn unite(parent: []u32, a: u32, b: u32) void {
    const ra = find(parent, a);
    const rb = find(parent, b);
    parent[@max(ra, rb)] = @min(ra, rb);
}

/// The connect response, from the shape rows and their components.
const Out = struct {
    rows: std.MultiArrayList(shapes.Shape).Slice,
    comp: []const u32,
    gates: []const []const u8,

    fn write(
        o: Out,
        arena: Allocator,
        w: *std.Io.Writer,
    ) (std.Io.Writer.Error || Allocator.Error)!void {
        assert(o.comp.len == o.rows.len);
        const n_comp = if (o.comp.len == 0) 0 else std.mem.max(u32, o.comp) + 1;
        // (net, component) per labelled shape, sorted and unique.
        var labels: std.ArrayList(Label) = .empty;
        for (o.rows.items(.net), o.comp) |net, c| {
            if (net) |name| try labels.append(arena, .{ .net = name, .comp = c });
        }
        std.mem.sortUnstable(Label, labels.items, {}, Label.lessThan);
        const unique = uniqueLabels(labels.items);
        var jw: std.json.Stringify = .{ .writer = w };
        try jw.beginObject();
        try jw.objectField("components");
        try jw.beginArray();
        for (0..n_comp) |c| try o.writeComponent(&jw, @intCast(c), unique);
        try jw.endArray();
        try writeNets(&jw, unique);
        try jw.objectField("shorts");
        try jw.beginArray();
        for (0..n_comp) |c| if (netCount(unique, @intCast(c)) > 1) try jw.write(c);
        try jw.endArray();
        try jw.objectField("opens");
        try jw.beginArray();
        var i: usize = 0;
        while (i < unique.len) {
            var j = i;
            while (j < unique.len and std.mem.eql(u8, unique[j].net, unique[i].net)) j += 1;
            if (j - i > 1) try jw.write(unique[i].net);
            i = j;
        }
        try jw.endArray();
        try jw.objectField("floating");
        try jw.beginArray();
        for (0..n_comp) |c| if (o.floating(@intCast(c), unique)) try jw.write(c);
        try jw.endArray();
        try jw.endObject();
    }

    fn writeComponent(
        o: Out,
        jw: *std.json.Stringify,
        c: u32,
        unique: []const Label,
    ) std.Io.Writer.Error!void {
        try jw.beginObject();
        try jw.objectField("shapes");
        try jw.beginArray();
        for (o.rows.items(.name), o.comp) |name, k| if (k == c) try jw.write(name);
        try jw.endArray();
        try jw.objectField("nets");
        try jw.beginArray();
        // ponytail: scans every label per component, O(components · labels).
        for (unique) |l| if (l.comp == c) try jw.write(l.net);
        try jw.endArray();
        try jw.endObject();
    }

    fn floating(o: Out, c: u32, unique: []const Label) bool {
        if (netCount(unique, c) > 0) return false;
        for (o.rows.items(.layer), o.comp) |layer, k| {
            if (k != c) continue;
            for (o.gates) |g| if (std.mem.eql(u8, g, layer)) return true;
        }
        return false;
    }
};

const Label = struct {
    net: []const u8,
    comp: u32,

    fn lessThan(_: void, a: Label, b: Label) bool {
        return switch (std.mem.order(u8, a.net, b.net)) {
            .lt => true,
            .gt => false,
            .eq => a.comp < b.comp,
        };
    }
};

fn uniqueLabels(sorted: []Label) []Label {
    var n: usize = 0;
    for (sorted) |l| {
        const prev = if (n > 0) sorted[n - 1] else null;
        const same_comp = prev != null and prev.?.comp == l.comp;
        const repeat = same_comp and std.mem.eql(u8, prev.?.net, l.net);
        if (repeat) continue;
        sorted[n] = l;
        n += 1;
    }
    return sorted[0..n];
}

fn netCount(unique: []const Label, c: u32) usize {
    var n: usize = 0;
    for (unique) |l| n += @intFromBool(l.comp == c);
    return n;
}

/// `"nets": {net: [component, ...]}`, nets sorted.
fn writeNets(jw: *std.json.Stringify, unique: []const Label) std.Io.Writer.Error!void {
    try jw.objectField("nets");
    try jw.beginObject();
    var i: usize = 0;
    while (i < unique.len) {
        try jw.objectField(unique[i].net);
        try jw.beginArray();
        var j = i;
        while (j < unique.len and std.mem.eql(u8, unique[j].net, unique[i].net)) : (j += 1) {
            try jw.write(unique[j].comp);
        }
        try jw.endArray();
        i = j;
    }
    try jw.endObject();
}

test "a via joins two metals into a short; an unlabelled poly floats" {
    var arena_state: std.heap.ArenaAllocator = .init(std.testing.allocator);
    defer arena_state.deinit();
    var diag: Diag = .{};
    const out = try connect(arena_state.allocator(),
        \\{"shapes": [
        \\ {"name": "a", "kind": "rect", "layer": "m1", "net": "A", "box": [0, 0, 10, 10]},
        \\ {"name": "v", "kind": "rect", "layer": "v1", "box": [2, 2, 4, 4]},
        \\ {"name": "b", "kind": "rect", "layer": "m2", "net": "B", "box": [0, 0, 10, 10]},
        \\ {"name": "g", "kind": "rect", "layer": "poly", "box": [10, 0, 20, 10]}],
        \\ "connects": [["m1", "m2", "v1"]], "gates": ["poly"]}
    , &diag);
    try std.testing.expectEqualStrings(
        \\{"components":[{"shapes":["a","v","b"],"nets":["A","B"]},{"shapes":["g"],"nets":[]}],
    ++
        \\"nets":{"A":[0],"B":[0]},"shorts":[0],"opens":[],"floating":[1]}
    , out);
}
