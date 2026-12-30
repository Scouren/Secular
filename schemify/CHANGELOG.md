# Changelog

## 0.3.1

- SKY130's transistors broke a rule at the gate contact (`licon.15`: 80 nm where 100 nm is asked). Run your layout
  scripts again: a layout drawn before has the mistake, and only GPurify's DRC marks it.

## 0.3.0

- The library is tested with Schemify's own checks, by every layout tool that is installed. In Schemify nothing changes:
  the Layout tab checks what a script draws.

## 0.2.1

- Device tiles for SKY130 and ASAP7, contradictions named by the line that made them.
