# tests/fuzz.py

One set of random controls and steps, one judge, for every platform. Python makes a page from a seed: which controls, what they are
called, in what mood the page is (`calm`, `slow`, `redraw`: draws itself anew after every change, `stall`: freezes for moments,
`shift`: things move). `page.html` draws it and reports by its own events what it was told. `move()` says for every kind of control
the ways to use it and what the page then has to know.

- `WRONG`: cu said done, and the page knows something else. `TOUCHED`: a control nobody named has changed. Neither may ever happen.
- `refused`: an error for something that can be done.

    python3 tests/fuzz.py --app <name or pid> --open "<browser> {url}" --pages 20 --seed 1 [--mood stall] [--kind select] [--out x.json]

A native app takes part by reading the same spec from `GET /spec` and posting `{n, seed, state}` to `/log`.
