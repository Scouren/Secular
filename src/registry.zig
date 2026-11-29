//! Implementation registry: JSON `{block, view, schema, impl, version}` →
//! a stored entry; JSON `{block, view, schema}` → `{impl, version}` or a
//! `MissingImplementation` error listing the block's other entries.
//! Cites: `python/rla/_ref.py` registry section;
//! relative-layout-atlas/docs/plan/03-runtime-types.md.
//!
//! Registries live in a `Table` of handles. A freed slot is never reused, so a
//! stale handle stays stale (`_ref` v0).
//!
//! Contents:
//! - `pub const Error = error{ OutOfMemory, BadRequest, Overflow, StaleHandle,
//!   DuplicateRegistration, MissingImplementation }`
//! - `pub const Table = struct`, `Table.deinit(table: *Table, gpa: Allocator) void`,
//!   `Table.new(table: *Table, gpa: Allocator) error{ OutOfMemory, Overflow }!u32`,
//!   `Table.free(table: *Table, arena: Allocator, h: i64, diag: *Diag) Error!void`
//! - `pub fn register(arena: Allocator, table: *Table, h: i64, text: []const u8, diag: *Diag)
//!   Error!void`
//! - `pub fn resolve(arena: Allocator, table: *Table, h: i64, text: []const u8, diag: *Diag)
//!   Error![]u8`

const std = @import("std");
const request = @import("request.zig");
const Allocator = std.mem.Allocator;
const assert = std.debug.assert;
const Diag = request.Diag;
const Value = request.Value;
const Reader = request.Reader;

/// `BadRequest`/`Overflow`: malformed request. `StaleHandle`: `h` was never
/// returned by `new` or was freed. `DuplicateRegistration`: the key is taken
/// (the registry is unchanged). `MissingImplementation`: no entry for the key.
pub const Error = error{
    OutOfMemory,
    BadRequest,
    Overflow,
    StaleHandle,
    DuplicateRegistration,
    MissingImplementation,
};

/// The registries a host holds, by handle. Owns every registry's memory.
pub const Table = struct {
    /// A registry's memory is its own arena over the table's `gpa`.
    slots: std.ArrayList(?Registry) = .empty,

    /// Frees every registry still open and the table itself.
    pub fn deinit(table: *Table, gpa: Allocator) void {
        for (table.slots.items) |*slot| if (slot.*) |*r| r.arena.deinit();
        table.slots.deinit(gpa);
    }

    /// Opens an empty registry; returns its handle, one past the last.
    /// Invalidates registry pointers taken before (none escape this file).
    pub fn new(table: *Table, gpa: Allocator) error{ OutOfMemory, Overflow }!u32 {
        if (table.slots.items.len >= handles_max) return error.Overflow;
        try table.slots.append(gpa, .{ .arena = .init(gpa) });
        assert(table.slots.items.len <= handles_max);
        return @intCast(table.slots.items.len - 1);
    }

    /// Frees registry `h`; its handle never becomes valid again.
    pub fn free(table: *Table, arena: Allocator, h: i64, diag: *Diag) Error!void {
        const r = try table.get(arena, h, diag);
        r.arena.deinit();
        table.slots.items[@intCast(h)] = null;
        assert(table.slots.items[@intCast(h)] == null);
    }

    fn get(table: *Table, arena: Allocator, h: i64, diag: *Diag) Error!*Registry {
        if (h >= 0 and h < table.slots.items.len) {
            if (table.slots.items[@intCast(h)]) |*r| return r;
        }
        try request.note(arena, diag, "StaleHandle: registry {d}", .{h});
        return error.StaleHandle;
    }
};

/// Handles are u32 and stay below this.
const handles_max = std.math.maxInt(u32);

const Entry = struct {
    key: [3][]const u8,
    /// `impl` as JSON, for `resolve`.
    impl_json: []const u8,
    /// `impl` as `_ref`'s f-string shows it: a string bare, else its JSON.
    impl_shown: []const u8,
    version: i64,
};

/// One registry. Everything it holds lives in `arena`, freed with it.
const Registry = struct {
    arena: std.heap.ArenaAllocator,
    /// `pack(key)` → index into `entries`.
    index: std.StringHashMapUnmanaged(u32) = .empty,
    entries: std.MultiArrayList(Entry) = .empty,
};

/// Stores the entry; `DuplicateRegistration` if its key is already present.
pub fn register(arena: Allocator, table: *Table, h: i64, text: []const u8, diag: *Diag) Error!void {
    const rd: Reader = .{ .arena = arena, .diag = diag };
    const root = try rd.parse(text);
    const key = try readKey(rd, root);
    const r = try table.get(arena, h, diag);
    const packed_key = try pack(arena, key);
    if (r.index.get(packed_key)) |at| {
        try request.note(arena, diag, "DuplicateRegistration: {s} already implemented by {s}", .{
            try pyList(arena, &key), r.entries.items(.impl_shown)[at],
        });
        return error.DuplicateRegistration;
    }
    const impl = try rd.field(root, "impl");
    const version = try readVersion(rd, try rd.field(root, "version"));
    const ra = r.arena.allocator();
    const impl_json = try std.json.Stringify.valueAlloc(ra, impl, .{});
    const entry: Entry = .{
        .key = .{ try ra.dupe(u8, key[0]), try ra.dupe(u8, key[1]), try ra.dupe(u8, key[2]) },
        .impl_json = impl_json,
        .impl_shown = if (impl == .string) try ra.dupe(u8, impl.string) else impl_json,
        .version = version,
    };
    try r.entries.append(ra, entry);
    try r.index.put(ra, try ra.dupe(u8, packed_key), @intCast(r.entries.len - 1));
    assert(r.index.count() == r.entries.len);
}

/// Returns `{"impl": ..., "version": n}` for the key, in `arena`.
pub fn resolve(
    arena: Allocator,
    table: *Table,
    h: i64,
    text: []const u8,
    diag: *Diag,
) Error![]u8 {
    const rd: Reader = .{ .arena = arena, .diag = diag };
    const root = try rd.parse(text);
    const key = try readKey(rd, root);
    const r = try table.get(arena, h, diag);
    if (r.index.get(try pack(arena, key))) |at| {
        const e = r.entries.get(at);
        return arena.print("{{\"impl\": {s}, \"version\": {d}}}", .{ e.impl_json, e.version });
    }
    var candidates: std.ArrayList([3][]const u8) = try .initCapacity(arena, r.entries.len);
    for (r.entries.items(.key)) |k| {
        if (std.mem.eql(u8, k[0], key[0])) candidates.appendAssumeCapacity(k);
    }
    assert(candidates.items.len <= r.entries.len);
    std.mem.sort([3][]const u8, candidates.items, {}, keyLess);
    var aw: std.Io.Writer.Allocating = .init(arena);
    const w = &aw.writer;
    pyMissing(w, &key, candidates.items) catch return error.OutOfMemory;
    try request.note(arena, diag, "MissingImplementation: {s}", .{aw.written()});
    return error.MissingImplementation;
}

// ---- private ----

fn readKey(rd: Reader, root: Value) Error![3][]const u8 {
    var key: [3][]const u8 = undefined;
    for (&key, [3][]const u8{ "block", "view", "schema" }) |*k, name| {
        k.* = try rd.stringAt(root, name);
    }
    return key;
}

/// `int(version)`: an integer, or a float truncated toward zero.
fn readVersion(rd: Reader, v: Value) Error!i64 {
    if (v == .float) {
        const t = @trunc(v.float);
        if (t >= -0x1p63 and t < 0x1p63) return @intFromFloat(t);
    }
    const i = try rd.int(v, "version");
    return std.math.cast(i64, i) orelse {
        try request.note(rd.arena, rd.diag, "Overflow: version {d} does not fit 64 bits", .{i});
        return error.Overflow;
    };
}

/// The key as one string, each part length-prefixed so no two keys collide.
fn pack(arena: Allocator, key: [3][]const u8) error{OutOfMemory}![]const u8 {
    return arena.print("{d}:{s}{d}:{s}{d}:{s}", .{
        key[0].len, key[0], key[1].len, key[1], key[2].len, key[2],
    });
}

fn keyLess(_: void, a: [3][]const u8, b: [3][]const u8) bool {
    for (a, b) |x, y| {
        switch (std.mem.order(u8, x, y)) {
            .lt => return true,
            .gt => return false,
            .eq => {},
        }
    }
    return false;
}

fn pyList(arena: Allocator, key: []const []const u8) error{OutOfMemory}![]const u8 {
    var aw: std.Io.Writer.Allocating = .init(arena);
    writePyList(&aw.writer, key) catch return error.OutOfMemory;
    return aw.written();
}

/// `json.dumps({'want': key, 'candidates': candidates})`, byte for byte.
fn pyMissing(w: *std.Io.Writer, key: []const []const u8, candidates: []const [3][]const u8) !void {
    try w.writeAll("{\"want\": ");
    try writePyList(w, key);
    try w.writeAll(", \"candidates\": [");
    for (candidates, 0..) |c, i| {
        if (i > 0) try w.writeAll(", ");
        try writePyList(w, &c);
    }
    try w.writeAll("]}");
}

/// A list of strings as `json.dumps` writes it: `", "` between items.
fn writePyList(w: *std.Io.Writer, items: []const []const u8) !void {
    try w.writeByte('[');
    for (items, 0..) |s, i| {
        if (i > 0) try w.writeAll(", ");
        try writePyString(w, s);
    }
    try w.writeByte(']');
}

/// A string as `json.dumps` writes it (`ensure_ascii`): every byte outside
/// printable ASCII escaped, code points above U+FFFF as surrogate pairs.
fn writePyString(w: *std.Io.Writer, s: []const u8) !void {
    // The request parser gave valid UTF-8; the iterator relies on it.
    assert(std.unicode.utf8ValidateSlice(s));
    try w.writeByte('"');
    var it: std.unicode.Utf8Iterator = .{ .bytes = s, .i = 0 };
    while (it.nextCodepoint()) |cp| {
        switch (cp) {
            '"' => try w.writeAll("\\\""),
            '\\' => try w.writeAll("\\\\"),
            '\n' => try w.writeAll("\\n"),
            '\r' => try w.writeAll("\\r"),
            '\t' => try w.writeAll("\\t"),
            0x08 => try w.writeAll("\\b"),
            0x0c => try w.writeAll("\\f"),
            0x20...0x21, 0x23...0x5b, 0x5d...0x7f => try w.writeByte(@intCast(cp)),
            0x10000...0x10ffff => {
                const u = cp - 0x10000;
                try w.print("\\u{x:0>4}\\u{x:0>4}", .{ 0xd800 + (u >> 10), 0xdc00 + (u & 0x3ff) });
            },
            else => try w.print("\\u{x:0>4}", .{cp}),
        }
    }
    try w.writeByte('"');
}

test "register, resolve, duplicate, missing, stale" {
    const gpa = std.testing.allocator;
    var arena_state: std.heap.ArenaAllocator = .init(gpa);
    defer arena_state.deinit();
    const arena = arena_state.allocator();
    var table: Table = .{};
    defer table.deinit(gpa);
    var diag: Diag = .{};
    const h = try table.new(gpa);
    try register(arena, &table, h,
        \\{"block": "Inv", "view": "layout", "schema": "sky130", "impl": "inv", "version": 2}
    , &diag);
    const found = try resolve(arena, &table, h,
        \\{"block": "Inv", "view": "layout", "schema": "sky130"}
    , &diag);
    try std.testing.expectEqualStrings("{\"impl\": \"inv\", \"version\": 2}", found);
    try std.testing.expectError(error.DuplicateRegistration, register(arena, &table, h,
        \\{"block": "Inv", "view": "layout", "schema": "sky130", "impl": "x", "version": 1}
    , &diag));
    try std.testing.expectEqualStrings(
        \\DuplicateRegistration: ["Inv", "layout", "sky130"] already implemented by inv
    , diag.msg);
    const missing = "{\"block\": \"Inv\", \"view\": \"schematic\", \"schema\": \"\u{e9}\"}";
    const lost = resolve(arena, &table, h, missing, &diag);
    try std.testing.expectError(error.MissingImplementation, lost);
    try std.testing.expectEqualStrings("MissingImplementation: {\"want\": [\"Inv\", " ++
        "\"schematic\", \"\\u00e9\"], \"candidates\": " ++
        "[[\"Inv\", \"layout\", \"sky130\"]]}", diag.msg);
    try table.free(arena, h, &diag);
    try std.testing.expectError(error.StaleHandle, table.free(arena, h, &diag));
    try std.testing.expectEqualStrings("StaleHandle: registry 0", diag.msg);
    try std.testing.expectEqual(@as(u32, 1), try table.new(gpa));
}
