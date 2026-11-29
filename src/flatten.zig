//! Hierarchy flattening: JSON `{cells, top}` (cells of shapes and
//! oriented, offset instances) → JSON `{shapes}`, every shape in top-cell
//! coordinates and named by its instance path (`a/b/name`).
//! Cites: `python/rla/_ref.py` `flatten`; the D4 table is its `ORIENT`.
//!
//! Output order is `_ref`'s depth-first order: a cell's shapes, then each
//! instance's subtree in turn. Every key of an input shape is kept; only
//! "name", "box" (rect) and "points" (any other kind) are rewritten.
//! Depth is bounded by `depth_max` (`_ref`: `TooDeep` past 64), so the walk
//! is an explicit stack of fixed size, not recursion.
//!
//! Contents:
//! - `pub const Error = error{ OutOfMemory, BadRequest, Overflow, TooDeep, UnknownCell }`
//! - `pub const Orient = enum(u8)`, `Orient.parse(name: []const u8) ?Orient`
//! - `pub const Transform = struct`, `Transform.identity`, `Transform.compose`,
//!   `Transform.apply`
//! - `pub fn flatten(arena: Allocator, text: []const u8, diag: *Diag) Error![]u8`

const std = @import("std");
const request = @import("request.zig");
const Allocator = std.mem.Allocator;
const assert = std.debug.assert;
const Diag = request.Diag;
const Value = request.Value;
const ObjectMap = request.ObjectMap;
const Reader = request.Reader;

/// `BadRequest`: malformed request (also an orientation name not in D4).
/// `Overflow`: a coordinate leaves i64. `TooDeep`: an instance path deeper
/// than `depth_max`. `UnknownCell`: an instance or `top` names no cell.
pub const Error = error{ OutOfMemory, BadRequest, Overflow, TooDeep, UnknownCell };

/// The eight orientations of the dihedral group D4.
pub const Orient = enum(u8) {
    R0,
    R90,
    R180,
    R270,
    MX,
    MY,
    MXR90,
    MYR90,

    /// Returns the orientation named `name`, or null.
    pub fn parse(name: []const u8) ?Orient {
        return std.meta.stringToEnum(Orient, name);
    }
};

/// `(x, y) → (a x + b y + tx, c x + d y + ty)`. Invariant: `a, b, c, d` is
/// one of the eight D4 matrices.
pub const Transform = struct {
    a: i64,
    b: i64,
    c: i64,
    d: i64,
    tx: i64,
    ty: i64,

    pub const identity: Transform = .{ .a = 1, .b = 0, .c = 0, .d = 1, .tx = 0, .ty = 0 };

    /// Returns `t` followed by a child placed with `o` at `(dx, dy)` in `t`'s frame.
    pub fn compose(t: Transform, o: Orient, dx: i64, dy: i64) error{Overflow}!Transform {
        const m = matrices[@backingInt(o)];
        const child: Transform = .{
            .a = t.a * m[0] + t.b * m[2],
            .b = t.a * m[1] + t.b * m[3],
            .c = t.c * m[0] + t.d * m[2],
            .d = t.c * m[1] + t.d * m[3],
            .tx = try addMul(t.tx, t.a, dx, t.b, dy),
            .ty = try addMul(t.ty, t.c, dx, t.d, dy),
        };
        assert(@abs(child.a) + @abs(child.b) == 1);
        assert(@abs(child.c) + @abs(child.d) == 1);
        return child;
    }

    /// Returns the image of `(x, y)`.
    pub fn apply(t: Transform, x: i64, y: i64) error{Overflow}![2]i64 {
        return .{ try addMul(t.tx, t.a, x, t.b, y), try addMul(t.ty, t.c, x, t.d, y) };
    }
};

const none = std.math.maxInt(u32);
/// `_ref` raises `TooDeep` when an instance path is deeper than this.
const depth_max = 64;

/// D4 matrices `(a, b, c, d)` in `Orient` order, as `_ref`'s `ORIENT`.
const matrices = [8][4]i64{
    .{ 1, 0, 0, 1 },  .{ 0, -1, 1, 0 }, .{ -1, 0, 0, -1 }, .{ 0, 1, -1, 0 },
    .{ 1, 0, 0, -1 }, .{ -1, 0, 0, 1 }, .{ 0, 1, 1, 0 },   .{ 0, -1, -1, 0 },
};

const ShapeKind = enum(u8) { rect, points };

/// A shape of some cell, read once per cell. Its points are
/// `xs[start..][0..len]`; a rect has two, `(l, b)` and `(r, t)`.
const InShape = struct {
    name: []const u8,
    start: u32,
    len: u32,
    kind: ShapeKind,
};

/// A shape of the flat output: input shape `in`, placed by visit `visit`,
/// its points at `out_x[start..][0..len]`.
const OutShape = struct {
    in: u32,
    visit: u32,
    start: u32,
};

const Flat = struct {
    cells: ObjectMap,
    /// Cell index → its first `in_shapes` row, `none` before its first visit.
    cell_first: []u32,
    /// Cell index → its number of `in_shapes` rows, set with `cell_first`.
    cell_len: []u32,
    in_shapes: std.MultiArrayList(InShape) = .empty,
    /// The input shape objects, cold: read only when writing the output.
    in_objects: std.ArrayList(ObjectMap) = .empty,
    in_x: std.ArrayList(i64) = .empty,
    in_y: std.ArrayList(i64) = .empty,
    out_shapes: std.MultiArrayList(OutShape) = .empty,
    out_x: std.ArrayList(i64) = .empty,
    out_y: std.ArrayList(i64) = .empty,
    /// Instance path of each visit, `"a/b/"`.
    prefixes: std.ArrayList([]const u8) = .empty,
};

/// One cell on the walk: its transform, instances and the next to expand.
const Frame = struct {
    t: Transform,
    insts: []const Value,
    prefix_len: u32,
    next: u32,
};

/// Flattens the request; returns `{"shapes": [...]}` in `arena`.
/// On error, `diag.msg` holds `_ref`'s `ValueError` text.
pub fn flatten(arena: Allocator, text: []const u8, diag: *Diag) Error![]u8 {
    const rd: Reader = .{ .arena = arena, .diag = diag };
    const root = try rd.parse(text);
    const cells = try rd.objectAt(root, "cells");
    const top = try rd.field(root, "top");
    var flat: Flat = .{
        .cells = cells,
        .cell_first = try arena.alloc(u32, cells.count()),
        .cell_len = try arena.alloc(u32, cells.count()),
    };
    @memset(flat.cell_first, none);
    try walk(rd, &flat, top);
    var aw: std.Io.Writer.Allocating = .init(arena);
    writeShapes(&aw.writer, &flat) catch return error.OutOfMemory;
    assert(aw.written().len >= "{\"shapes\":[]}".len);
    return aw.written();
}

// ---- private ----

fn addMul(base: i64, p: i64, x: i64, q: i64, y: i64) error{Overflow}!i64 {
    const px = try std.math.mul(i64, p, x);
    const qy = try std.math.mul(i64, q, y);
    return std.math.add(i64, try std.math.add(i64, px, qy), base);
}

/// Depth-first walk from `top`, with a fixed stack of `depth_max + 1` frames.
fn walk(rd: Reader, flat: *Flat, top: Value) Error!void {
    var stack: [depth_max + 1]Frame = undefined;
    var prefix: std.ArrayList(u8) = .empty;
    stack[0] = try visit(rd, flat, top, Transform.identity, prefix.items);
    var depth: u32 = 0;
    // Bound: every instance is expanded once; ends when the top frame has no more.
    while (true) {
        assert(depth <= depth_max);
        const f = &stack[depth];
        if (f.next == f.insts.len) {
            if (depth == 0) return;
            depth -= 1;
            continue;
        }
        const inst = f.insts[f.next];
        f.next += 1;
        const orient_name = try rd.stringAt(inst, "orient");
        const orient = Orient.parse(orient_name) orelse
            return rd.fail("orient '{s}' is not in D4", .{orient_name});
        const dx = try int64(rd, try rd.field(inst, "dx"));
        const dy = try int64(rd, try rd.field(inst, "dy"));
        const child = try f.t.compose(orient, dx, dy);
        const cell = try rd.field(inst, "cell");
        const name = try rd.stringAt(inst, "name");
        prefix.shrinkRetainingCapacity(f.prefix_len);
        try prefix.appendSlice(rd.arena, name);
        try prefix.append(rd.arena, '/');
        if (depth + 1 > depth_max) {
            try request.note(rd.arena, rd.diag, "TooDeep: {s}", .{prefix.items});
            return error.TooDeep;
        }
        stack[depth + 1] = try visit(rd, flat, cell, child, prefix.items);
        depth += 1;
    }
}

/// Enters cell `name` under `t`: emits its shapes, returns its frame.
fn visit(rd: Reader, flat: *Flat, name: Value, t: Transform, prefix: []const u8) Error!Frame {
    const index = if (name == .string) flat.cells.getIndex(name.string) else null;
    const c: u32 = @intCast(index orelse {
        const shown = if (name == .string)
            name.string
        else
            try std.json.Stringify.valueAlloc(rd.arena, name, .{});
        try request.note(rd.arena, rd.diag, "UnknownCell: {s}", .{shown});
        return error.UnknownCell;
    });
    const cell = flat.cells.values()[c];
    if (flat.cell_first[c] == none) try readCell(rd, flat, c, cell);
    const visit_index: u32 = @intCast(flat.prefixes.items.len);
    try flat.prefixes.append(rd.arena, try rd.arena.dupe(u8, prefix));
    const first = flat.cell_first[c];
    const count = flat.cell_len[c];
    assert(first + count <= flat.in_shapes.len);
    const shapes = flat.in_shapes.slice();
    try flat.out_shapes.ensureUnusedCapacity(rd.arena, count);
    for (first..first + count) |s| {
        const start: u32 = @intCast(flat.out_x.items.len);
        const from = shapes.items(.start)[s];
        const len = shapes.items(.len)[s];
        try flat.out_x.ensureUnusedCapacity(rd.arena, len);
        try flat.out_y.ensureUnusedCapacity(rd.arena, len);
        try place(t, flat.in_x.items[from..][0..len], flat.in_y.items[from..][0..len], flat);
        if (shapes.items(.kind)[s] == .rect) {
            box(flat.out_x.items[start..], flat.out_y.items[start..]);
        }
        const row: OutShape = .{ .in = @intCast(s), .visit = visit_index, .start = start };
        flat.out_shapes.appendAssumeCapacity(row);
    }
    const insts = if (Reader.fieldOr(cell, "insts")) |v| try rd.array(v, "insts") else &.{};
    return .{ .t = t, .insts = insts, .prefix_len = @intCast(prefix.len), .next = 0 };
}

/// Appends the image of every point under `t`. Asserts capacity is reserved.
fn place(t: Transform, xs: []const i64, ys: []const i64, flat: *Flat) error{Overflow}!void {
    assert(xs.len == ys.len);
    assert(flat.out_x.unusedCapacitySlice().len >= xs.len);
    for (xs, ys) |x, y| {
        const p = try t.apply(x, y);
        flat.out_x.appendAssumeCapacity(p[0]);
        flat.out_y.appendAssumeCapacity(p[1]);
    }
}

/// Orders a transformed rect's two corners into `(min, min), (max, max)`.
fn box(xs: []i64, ys: []i64) void {
    assert(xs.len == 2);
    assert(ys.len == 2);
    const x0 = @min(xs[0], xs[1]);
    const y0 = @min(ys[0], ys[1]);
    xs[1] = @max(xs[0], xs[1]);
    ys[1] = @max(ys[0], ys[1]);
    xs[0] = x0;
    ys[0] = y0;
}

/// Reads cell `c`'s shapes into the input tables, once.
fn readCell(rd: Reader, flat: *Flat, c: u32, cell: Value) Error!void {
    assert(flat.cell_first[c] == none);
    _ = try rd.object(cell, "cell");
    const shapes = if (Reader.fieldOr(cell, "shapes")) |v| try rd.array(v, "shapes") else &.{};
    flat.cell_first[c] = @intCast(flat.in_shapes.len);
    flat.cell_len[c] = @intCast(shapes.len);
    for (shapes) |s| {
        const obj = try rd.object(s, "shape");
        const name = try rd.stringAt(s, "name");
        const kind_value = try rd.field(s, "kind");
        const is_rect = kind_value == .string and std.mem.eql(u8, kind_value.string, "rect");
        const start: u32 = @intCast(flat.in_x.items.len);
        if (is_rect) {
            const b = try rd.arrayAt(s, "box");
            if (b.len != 4) return rd.fail("box has {d} items, not 4", .{b.len});
            // (l, b, r, t) → points (l, b), (r, t).
            for (b, 0..) |v, i| {
                const list = if (i % 2 == 0) &flat.in_x else &flat.in_y;
                try list.append(rd.arena, try int64(rd, v));
            }
        } else {
            for (try rd.arrayAt(s, "points")) |p| {
                const xy = try rd.pair(p, "point");
                try flat.in_x.append(rd.arena, try narrow(rd, xy[0]));
                try flat.in_y.append(rd.arena, try narrow(rd, xy[1]));
            }
        }
        assert(flat.in_y.items.len == flat.in_x.items.len);
        try flat.in_shapes.append(rd.arena, .{
            .name = name,
            .start = start,
            .len = @intCast(flat.in_x.items.len - start),
            .kind = if (is_rect) .rect else .points,
        });
        try flat.in_objects.append(rd.arena, obj);
    }
}

fn int64(rd: Reader, v: Value) request.Error!i64 {
    return narrow(rd, try rd.int(v, "coordinate"));
}

fn narrow(rd: Reader, v: i128) request.Error!i64 {
    return std.math.cast(i64, v) orelse {
        try request.note(rd.arena, rd.diag, "Overflow: coordinate {d} does not fit 64 bits", .{v});
        return error.Overflow;
    };
}

/// Writes every output shape: its input object's keys in order, with
/// "name", and "box" or "points", replaced.
fn writeShapes(w: *std.Io.Writer, flat: *Flat) std.Io.Writer.Error!void {
    var jw: std.json.Stringify = .{ .writer = w };
    try jw.beginObject();
    try jw.objectField("shapes");
    try jw.beginArray();
    const outs = flat.out_shapes.slice();
    const ins = flat.in_shapes.slice();
    assert(flat.in_objects.items.len == ins.len);
    assert(flat.out_x.items.len == flat.out_y.items.len);
    for (outs.items(.in), outs.items(.visit), outs.items(.start)) |in, v, start| {
        const kind = ins.items(.kind)[in];
        const len = ins.items(.len)[in];
        const xs = flat.out_x.items[start..][0..len];
        const ys = flat.out_y.items[start..][0..len];
        var it = flat.in_objects.items[in].iterator();
        try jw.beginObject();
        while (it.next()) |entry| {
            const key = entry.key_ptr.*;
            try jw.objectField(key);
            if (std.mem.eql(u8, key, "name")) {
                try jw.beginWriteRaw();
                try w.writeByte('"');
                try std.json.Stringify.encodeJsonStringChars(flat.prefixes.items[v], .{}, w);
                try std.json.Stringify.encodeJsonStringChars(ins.items(.name)[in], .{}, w);
                try w.writeByte('"');
                jw.endWriteRaw();
            } else if (kind == .rect and std.mem.eql(u8, key, "box")) {
                try jw.write([4]i64{ xs[0], ys[0], xs[1], ys[1] });
            } else if (kind == .points and std.mem.eql(u8, key, "points")) {
                try jw.beginArray();
                for (xs, ys) |x, y| try jw.write([2]i64{ x, y });
                try jw.endArray();
            } else {
                try jw.write(entry.value_ptr.*);
            }
        }
        try jw.endObject();
    }
    try jw.endArray();
    try jw.endObject();
}

test "D4 compose: rotations add, mirrors are involutions" {
    const id = Transform.identity;
    const r90 = try id.compose(.R90, 0, 0);
    const r180 = try r90.compose(.R90, 0, 0);
    try std.testing.expectEqual(try id.compose(.R180, 0, 0), r180);
    try std.testing.expectEqual(id, try (try id.compose(.MX, 0, 0)).compose(.MX, 0, 0));
    const r90_mx = try (try id.compose(.R90, 0, 0)).compose(.MX, 0, 0);
    try std.testing.expectEqual(try id.compose(.MXR90, 0, 0), r90_mx);
    const placed = try (try id.compose(.R90, 10, 0)).compose(.R0, 5, 0);
    try std.testing.expectEqual([2]i64{ 9, 5 }, try placed.apply(0, 1));
}

test "D4: every orientation has an inverse in the group" {
    for (std.enums.values(Orient)) |o| {
        const t = try Transform.identity.compose(o, 3, -7);
        var found = false;
        for (std.enums.values(Orient)) |inv| {
            const back = try t.compose(inv, 0, 0);
            if (back.a == 1 and back.b == 0 and back.c == 0 and back.d == 1) found = true;
        }
        try std.testing.expect(found);
        try std.testing.expectEqual([2]i64{ 3, -7 }, try t.apply(0, 0));
    }
}

test "flatten names by path, keeps extra keys, and bounds depth" {
    var arena_state: std.heap.ArenaAllocator = .init(std.testing.allocator);
    defer arena_state.deinit();
    const arena = arena_state.allocator();
    var diag: Diag = .{};
    const out = try flatten(arena,
        \\{"top": "T", "cells": {
        \\ "T": {"insts": [{"name": "u", "cell": "U", "orient": "R90", "dx": 10, "dy": 0}]},
        \\ "U": {"shapes": [{"name": "r", "kind": "rect", "layer": "m1", "box": [0, 0, 2, 1]}]}}}
    , &diag);
    try std.testing.expectEqualStrings(
        \\{"shapes":[{"name":"u/r","kind":"rect","layer":"m1","box":[9,0,10,2]}]}
    , out);
    try std.testing.expectError(error.TooDeep, flatten(arena,
        \\{"top": "A", "cells": {
        \\ "A": {"insts": [{"name": "a", "cell": "A", "orient": "R0", "dx": 0, "dy": 0}]}}}
    , &diag));
    try std.testing.expectError(error.UnknownCell, flatten(arena,
        \\{"top": "B", "cells": {}}
    , &diag));
    try std.testing.expectEqualStrings("UnknownCell: B", diag.msg);
}
