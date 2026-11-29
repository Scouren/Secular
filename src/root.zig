//! The `rla` module: the native core behind `rla._core`. Each entry takes
//! a JSON request and an arena, and returns JSON (or GDSII bytes) in it.
//! Cites: `python/rla/_ref.py`, the specification every entry matches.
//!
//! Contents:
//! - `pub const request`, `pub const registry`, `pub const rational`, `pub const solve`,
//!   `pub const flatten`, `pub const gds`, `pub const gds_read` (the modules)
//! - `pub const region`, `pub const connect`, `pub const check` (geometry modules)

pub const request = @import("request.zig");
pub const registry = @import("registry.zig");
pub const rational = @import("rational.zig");
pub const solve = @import("solve.zig");
pub const flatten = @import("flatten.zig");
pub const gds = @import("gds.zig");
pub const gds_read = @import("gds_read.zig");
/// Manhattan regions (ADR-5), connectivity (ADR-4), rule kernels (plan 12 §4).
pub const region = @import("region.zig");
pub const connect = @import("connect.zig");
pub const check = @import("check.zig");

test {
    _ = region;
    _ = @import("shapes.zig");
    _ = @import("contour.zig");
    _ = connect;
    _ = check;
    _ = @import("check_route.zig");
    _ = request;
    _ = registry;
    _ = rational;
    _ = solve;
    _ = flatten;
    _ = gds;
    _ = gds_read;
}
