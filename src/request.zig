//! Request reading: JSON request text → `std.json.Value` tree, and typed
//! reads off it that turn a malformed request into `error.BadRequest` with
//! a `Diag` message instead of a crash.
//! Cites: `python/rla/_ref.py`, which reads the same keys with `r["key"]`.
//!
//! `_ref` raises `KeyError`, `TypeError` or `json.JSONDecodeError` for a
//! malformed request; this file raises `BadRequest: ...` for all of them.
//! Only the coded errors `_ref` raises itself are part of the contract.
//!
//! Contents:
//! - `pub const Value`, `pub const ObjectMap` (std.json's)
//! - `pub const Diag = struct`
//! - `pub const Error = error{ OutOfMemory, BadRequest, Overflow }`
//! - `pub fn note(arena: Allocator, diag: *Diag, comptime fmt: []const u8, args: anytype)
//!   error{OutOfMemory}!void`
//! - `pub const Reader = struct`, with `fail`, `parse`, `field`, `fieldOr`, `object`, `array`,
//!   `string`, `int`, `float`, `pair`, and `arrayAt`, `stringAt`, `intAt`, `objectAt`
//!   (the same reads of `obj[key]`)

const std = @import("std");
const Allocator = std.mem.Allocator;
const assert = std.debug.assert;
pub const Value = std.json.Value;
pub const ObjectMap = std.json.ObjectMap;

/// The message of the error a call returned: `"Code: message"`, the text
/// `_ref` puts in its `ValueError`. Empty until a call fails.
pub const Diag = struct {
    msg: []const u8 = "",
};

/// `BadRequest`: the text is not JSON, or a key is missing or of the wrong
/// type. `Overflow`: a number does not fit the native width (i128).
pub const Error = error{ OutOfMemory, BadRequest, Overflow };

/// Reads one request; every message and value lives in `arena`.
pub const Reader = struct {
    arena: Allocator,
    diag: *Diag,

    /// Notes `BadRequest: <fmt>` and returns `error.BadRequest`.
    pub fn fail(rd: Reader, comptime fmt: []const u8, args: anytype) Error {
        try note(rd.arena, rd.diag, "BadRequest: " ++ fmt, args);
        return error.BadRequest;
    }

    /// Parses `text`; a repeated key keeps its last value, as `json.loads`.
    pub fn parse(rd: Reader, text: []const u8) Error!Value {
        return std.json.parseFromSliceLeaky(Value, rd.arena, text, .{
            .duplicate_field_behavior = .use_last,
        }) catch |e| switch (e) {
            error.OutOfMemory => error.OutOfMemory,
            else => rd.fail("invalid JSON ({t})", .{e}),
        };
    }

    /// Returns `obj[key]`; `BadRequest` when `obj` is not an object or lacks `key`.
    pub fn field(rd: Reader, obj: Value, key: []const u8) Error!Value {
        if (obj != .object) return rd.fail("'{s}' read from a non-object", .{key});
        return obj.object.get(key) orelse rd.fail("missing key '{s}'", .{key});
    }

    /// Returns `obj[key]`, or null when `obj` is not an object or lacks `key`.
    pub fn fieldOr(obj: Value, key: []const u8) ?Value {
        if (obj != .object) return null;
        return obj.object.get(key);
    }

    /// Returns `v` as an object; `what` names it in the message.
    pub fn object(rd: Reader, v: Value, what: []const u8) Error!ObjectMap {
        if (v == .object) return v.object;
        return rd.fail("{s} is not an object", .{what});
    }

    /// Returns the items of `v`; borrowed from the tree.
    pub fn array(rd: Reader, v: Value, what: []const u8) Error![]const Value {
        if (v == .array) return v.array.items;
        return rd.fail("{s} is not an array", .{what});
    }

    /// Returns `v` as a string; borrowed from the tree.
    pub fn string(rd: Reader, v: Value, what: []const u8) Error![]const u8 {
        if (v == .string) return v.string;
        return rd.fail("{s} is not a string", .{what});
    }

    /// Returns `v` as an integer. A JSON float is refused: `_ref` documents
    /// integers (DBU, coefficients) and this core takes only those.
    pub fn int(rd: Reader, v: Value, what: []const u8) Error!i128 {
        switch (v) {
            .integer => |i| return i,
            .number_string => |s| return std.fmt.parseInt(i128, s, 10) catch {
                const fmt = "Overflow: {s} = {s} does not fit 128 bits";
                try note(rd.arena, rd.diag, fmt, .{ what, s });
                return error.Overflow;
            },
            else => return rd.fail("{s} is not an integer", .{what}),
        }
    }

    /// Returns `v` as a finite float; an integer converts as Python's `int / 16` would.
    pub fn float(rd: Reader, v: Value, what: []const u8) Error!f64 {
        return switch (v) {
            .integer => |i| @floatFromInt(i),
            .float => |f| f,
            else => rd.fail("{s} is not a finite number", .{what}),
        };
    }

    /// Returns `v` as a two-integer array `[x, y]`.
    pub fn pair(rd: Reader, v: Value, what: []const u8) Error![2]i128 {
        const items = try rd.array(v, what);
        if (items.len != 2) return rd.fail("{s} has {d} items, not 2", .{ what, items.len });
        return .{ try rd.int(items[0], what), try rd.int(items[1], what) };
    }

    /// `array(field(obj, key), key)`.
    pub fn arrayAt(rd: Reader, obj: Value, key: []const u8) Error![]const Value {
        return rd.array(try rd.field(obj, key), key);
    }

    /// `string(field(obj, key), key)`.
    pub fn stringAt(rd: Reader, obj: Value, key: []const u8) Error![]const u8 {
        return rd.string(try rd.field(obj, key), key);
    }

    /// `int(field(obj, key), key)`.
    pub fn intAt(rd: Reader, obj: Value, key: []const u8) Error!i128 {
        return rd.int(try rd.field(obj, key), key);
    }

    /// `object(field(obj, key), key)`.
    pub fn objectAt(rd: Reader, obj: Value, key: []const u8) Error!ObjectMap {
        return rd.object(try rd.field(obj, key), key);
    }
};

/// Sets `diag.msg` to the formatted message, allocated in `arena`.
pub fn note(
    arena: Allocator,
    diag: *Diag,
    comptime fmt: []const u8,
    args: anytype,
) error{OutOfMemory}!void {
    diag.msg = try arena.print(fmt, args);
    assert(diag.msg.len > 0);
}

test "parse keeps the last of a repeated key" {
    var arena_state: std.heap.ArenaAllocator = .init(std.testing.allocator);
    defer arena_state.deinit();
    var diag: Diag = .{};
    const rd: Reader = .{ .arena = arena_state.allocator(), .diag = &diag };
    const v = try rd.parse("{\"a\": 1, \"a\": 2}");
    try std.testing.expectEqual(@as(i128, 2), try rd.intAt(v, "a"));
    try std.testing.expectError(error.BadRequest, rd.parse("{"));
    try std.testing.expect(std.mem.startsWith(u8, diag.msg, "BadRequest: "));
    const big: Value = .{ .number_string = "1000000000000000000000000000000000000000000" };
    try std.testing.expectError(error.Overflow, rd.int(big, "n"));
}
