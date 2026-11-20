# gDeck

**gDeck** is a touchscreen app for the **Onefinity Redline** controller, installed next to the stock
RealTime CNC RTS-X app with a startup selector. This repo also holds the research, tools and fixes behind it.

- [`docs/custom-ui.md`](docs/custom-ui.md): gDeck itself (`ui/`), its communication layer (`comm/`, see
  [`docs/comm-layer.md`](docs/comm-layer.md)) and the launcher (`launcher/`).
- [`docs/protocol.md`](docs/protocol.md): USB protocol between the Redline touchscreen and the controller box.

RealTime's software is not included. You need your own copy of the official RTS-X update file.
Nothing here has been run on real Redline hardware yet. Air-cut test anything that affects motion.
