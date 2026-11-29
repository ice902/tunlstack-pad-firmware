# Contributing

Thank you for helping. Issues and pull requests are welcome.

Two files work differently: `firmware/tunl_protocol.h` and
`flasher/tunlpadflash/winhid.py`. The TUNLstack app uses the same two files under
its own licence, so the maintainer alone changes them. If you find a problem in
either file, open an issue that describes it in words. Please do not paste
replacement code for these two files, because it cannot be used. A pull request
that changes either file is closed without being merged, and its code is not
copied.

The files under `firmware/` are kept in step with the maintainer's own copy. An
accepted change there is made again by hand, so it can take until the next release
to appear.

Everything you send is licensed under the same terms as the files it changes (see
[`NOTICE.md`](NOTICE.md)).
