//! Exact rationals over i128: the arithmetic `solve.zig` eliminates with,
//! numbers in, numbers out, every overflow an `error.Overflow`, never a wrap.
//! Cites: `python/rla/_ref.py` (`fractions.Fraction`, whose results these match;
//! `math.floor` / `math.ceil`).
//!
//! Contents:
//! - `pub const Q = struct`, `Q.zero`, `Q.int(n: i128) Q`,
//!   `Q.make(num: i128, den: i128) error{Overflow}!Q`, `Q.add`, `Q.mul`, `Q.div`, `Q.neg`
//!   (`(a: Q, b: Q) error{Overflow}!Q`), `Q.floor(a: Q) i128`, `Q.ceil(a: Q) i128`

const std = @import("std");
const assert = std.debug.assert;

/// An exact rational. Invariant: `den > 0` and `gcd(|num|, den) == 1`;
/// every constructor and operation returns it normalized.
pub const Q = struct {
    num: i128,
    den: i128,

    pub const zero: Q = .{ .num = 0, .den = 1 };

    /// Returns `n / 1`.
    pub fn int(n: i128) Q {
        return .{ .num = n, .den = 1 };
    }

    /// Returns `num / den` normalized. Asserts that `den != 0`.
    pub fn make(num: i128, den: i128) error{Overflow}!Q {
        assert(den != 0);
        if (num == 0) return zero;
        const n = if (den < 0) try std.math.sub(i128, 0, num) else num;
        const d = if (den < 0) try std.math.sub(i128, 0, den) else den;
        const g: i128 = @intCast(std.math.gcd(@abs(n), @abs(d)));
        const q: Q = .{ .num = @divExact(n, g), .den = @divExact(d, g) };
        assert(q.den > 0);
        return q;
    }

    /// Returns `a + b`.
    pub fn add(a: Q, b: Q) error{Overflow}!Q {
        const g: i128 = @intCast(std.math.gcd(@abs(a.den), @abs(b.den)));
        const bd = @divExact(b.den, g);
        const num = try std.math.add(
            i128,
            try std.math.mul(i128, a.num, bd),
            try std.math.mul(i128, b.num, @divExact(a.den, g)),
        );
        return make(num, try std.math.mul(i128, a.den, bd));
    }

    /// Returns `a * b`, cross-reduced first so fewer products overflow.
    pub fn mul(a: Q, b: Q) error{Overflow}!Q {
        if (a.num == 0 or b.num == 0) return zero;
        const g1: i128 = @intCast(std.math.gcd(@abs(a.num), @abs(b.den)));
        const g2: i128 = @intCast(std.math.gcd(@abs(b.num), @abs(a.den)));
        return make(
            try std.math.mul(i128, @divExact(a.num, g1), @divExact(b.num, g2)),
            try std.math.mul(i128, @divExact(a.den, g2), @divExact(b.den, g1)),
        );
    }

    /// Returns `a / b`. Asserts that `b` is not zero.
    pub fn div(a: Q, b: Q) error{Overflow}!Q {
        assert(b.num != 0);
        return mul(a, try make(b.den, b.num));
    }

    /// Returns `-a`.
    pub fn neg(a: Q) error{Overflow}!Q {
        return .{ .num = try std.math.sub(i128, 0, a.num), .den = a.den };
    }

    /// Returns the greatest integer `<= a` (Python `math.floor`).
    pub fn floor(a: Q) i128 {
        return @divFloor(a.num, a.den);
    }

    /// Returns the least integer `>= a` (Python `math.ceil`).
    pub fn ceil(a: Q) i128 {
        return @divFloor(a.num, a.den) + @intFromBool(@mod(a.num, a.den) != 0);
    }
};

test "rationals normalize and round like Python" {
    const half = try Q.make(1, -2);
    try std.testing.expectEqual(@as(i128, -1), half.num);
    try std.testing.expectEqual(@as(i128, 2), half.den);
    try std.testing.expectEqual(@as(i128, -1), half.floor());
    try std.testing.expectEqual(@as(i128, 0), half.ceil());
    const sum = try (try Q.make(1, 6)).add(try Q.make(1, 3));
    try std.testing.expectEqual(@as(i128, 1), sum.num);
    try std.testing.expectEqual(@as(i128, 2), sum.den);
    try std.testing.expectError(error.Overflow, Q.int(std.math.maxInt(i128)).add(Q.int(1)));
}
