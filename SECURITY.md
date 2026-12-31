# Security policy

## Supported versions

Security fixes target the current `main` branch and the newest release.

## Reporting a vulnerability

Use GitHub's private reporting:
[Report a vulnerability](https://github.com/cubiix3/Kova-Image/security/advisories/new).
Please do not open a public issue with exploit details, weaponised files or personal data. Include
the version or commit, the Windows version, steps to reproduce, the expected impact and a minimal
sample if it is safe to share.

## Scope

Every image, video and audio file is untrusted input, and so is everything a decoder process
reports back. With Explorer thumbnails enabled, files are decoded for every program that shows
thumbnails, without the user opening them.

Relevant are memory corruption in a codec, an escape from the decoder process, resource exhaustion
that affects more than the current file, wrong results in the interface process, unintended changes
to files, and any network access. [docs/SECURITY_ARCHITECTURE.md](docs/SECURITY_ARCHITECTURE.md)
describes the boundaries and the known gaps.
