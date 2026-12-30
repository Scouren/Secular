# Secular

Analog layouts written as relations instead of coordinates: this device right of that one by 300 nm,
this pair symmetric about that axis. Change a width and everything that depends on it moves.

| Use it for | Where |
|---|---|
| A layout from a script: transistors, guard rings, contacts, routes, whole cells | a Python script of the project, `import rla` |
| A first layout of a cell you drew | ask the agent to lay it out |

What it makes is a GDS with labelled pins, so the DRC and LVS on the Layout tab check it like any other.
Devices come with it for SKY130 and ASAP7.

It needs the project's PDK, and KLayout or Magic with netgen from the Layout tab to check the result. The
library is [Secular](https://github.com/Scouren/Secular), with a manual and 170 example circuits.
