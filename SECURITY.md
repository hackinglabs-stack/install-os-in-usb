# Security policy

🇮🇹 [Versione italiana](SECURITY.it.md)

## Why this matters here

This program runs with administrator privileges and writes directly to block devices.
A flaw can mean an erased disk, so we take reports seriously and would rather hear about
a suspicion than miss a real problem.

## Supported versions

The project is in pre-alpha. Only the latest commit on `main` is supported; there are no
released versions to patch yet.

## Reporting a vulnerability

**Please do not open a public issue for a security problem.**

Report it privately, in either of these ways:

1. **GitHub private advisory** — on the
   [Security tab](https://github.com/hackinglabs-stack/install-os-in-usb/security/advisories/new),
   choose "Report a vulnerability". This is the preferred route.
2. **Email** — write to **info@hackinglabs.it** with "install-os-in-usb security" in the subject.

Useful things to include: what the problem is, how to reproduce it, which commit you tested,
your operating system, and what an attacker (or an unlucky user) could end up losing.

## What happens next

- We aim to acknowledge a report within **7 days**.
- We will tell you whether we can reproduce it and what we plan to do.
- Once a fix is published we will credit you by name or handle, unless you prefer otherwise.

## Scope

In scope: anything in this repository — in particular device selection, partitioning,
privilege escalation, and the handling of ISO files and command lines.

Out of scope: vulnerabilities in QEMU, wimlib, Windows, or the Linux distributions being
installed. Please report those to the relevant project. We are happy to help you work out
where a problem belongs if it is not obvious.
