//! Build: `src/` → the `rla` module, its tests, the lint gate, and the
//! CPython extension `python/rla/_core.abi3.so`.
//! Cites: SpiceRack `build.zig` (the `py` step) and `lint/lint.zig` (the gate).
//!
//! Run inside the flake's shell: `nix develop -c zig build test|lint|py`
//! (Zig 0.18.0-dev.1151, python3).
//!
//! Contents:
//! - `pub fn build(b: *std.Build) void`

const std = @import("std");

pub fn build(b: *std.Build) void {
    const target = b.standardTargetOptions(.{});
    const optimize = b.standardOptimizeOption(.{});

    const rla = b.addModule("rla", .{
        .root_source_file = b.path("src/root.zig"),
        .target = target,
        .optimize = optimize,
    });

    // No test run and no install from a tree that breaks a rule.
    const lint_step = lint(b);
    const test_step = b.step("test", "Run the Zig unit tests");
    test_step.dependOn(lint_step);
    test_step.dependOn(&b.addRunArtifact(b.addTest(.{ .root_module = rla })).step);
    b.getInstallStep().dependOn(lint_step);

    // The examples catalogue (examples/EXAMPLES.md) is generated from the verified
    // records in examples/real/: `zig build examples` rewrites it, and `zig build test`
    // fails when it is stale.
    b.step("examples", "Regenerate the catalogue in examples/EXAMPLES.md")
        .dependOn(&examplesIndex(b, false).step);
    test_step.dependOn(&examplesIndex(b, true).step);

    // The CPython extension module, `zig build py`. It is built against the
    // limited C API and resolves the interpreter's symbols when loaded, so
    // no Python headers or libraries are needed to build it.
    const pyext = b.addLibrary(.{
        .name = "_core",
        .linkage = .dynamic,
        .root_module = b.createModule(.{
            .root_source_file = b.path("src/host/pyext.zig"),
            // Zig's own TLS is not set up in a dlopen'd library; glibc's is.
            .link_libc = true,
            .target = target,
            .optimize = optimize,
            .imports = &.{.{ .name = "rla", .module = rla }},
        }),
    });
    pyext.linker_allow_shlib_undefined = true;
    // The tests also compile the extension: a host-only mistake fails `zig build test`.
    test_step.dependOn(&pyext.step);
    const install_py = b.addInstallFileWithDir(
        pyext.getEmittedBin(),
        .{ .custom = "../python/rla" },
        "_core.abi3.so",
    );
    install_py.step.dependOn(lint_step);
    b.step("py", "Build the Python extension into python/rla/_core.abi3.so")
        .dependOn(&install_py.step);
}

// ---- private ----

/// `scripts/examples_index.py`, writing the catalogue or (`check`) only comparing it.
fn examplesIndex(b: *std.Build, check: bool) *std.Build.Step.Run {
    const run = b.addSystemCommand(&.{ "python3", "-I" });
    run.addFileArg(b.path("scripts/examples_index.py"));
    if (check) run.addArg("--check");
    run.setCwd(b.path("."));
    run.has_side_effects = true; // the records are not declared inputs: run on every build
    return run;
}

/// `zig fmt --check` over every Zig file, then `lint/perf_tidy.py` over `src`
/// and this file.
fn lint(b: *std.Build) *std.Build.Step {
    const step = b.step("lint", "Check formatting and the performance rules");
    step.dependOn(&b.addFmt(.{
        .paths = &.{ b.path("build.zig"), b.path("src") },
        .check = true,
    }).step);
    const tidy = b.addSystemCommand(&.{ "python3", "-I" });
    tidy.addFileArg(b.path("lint/perf_tidy.py"));
    tidy.addArgs(&.{ "src", "build.zig" });
    tidy.setCwd(b.path("."));
    tidy.has_side_effects = true; // the sources are not declared inputs: check on every build
    step.dependOn(&tidy.step);
    return step;
}
