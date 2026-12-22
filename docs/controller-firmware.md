# Controller firmware on the Redline (stock or RTS-CE)

gDeck runs on RealTime's stock firmware or on [RTS-CE](https://github.com/RealTime-CNC/rts-ce), their
open-source grblHAL firmware. **Setup** > **Preferences** > **Controller firmware** must match the
firmware that's on the controller.

## Before you install RTS-CE

RTS-CE replaces RealTime's bootloader. To go back to stock, you need a full backup of your own
controller's flash, made before you install it. Keep it as `~/.config/gdeck/firmware/stock-flash.bin` on
the touchscreen computer. It contains RealTime's code, so don't publish it.

## Install RTS-CE

Follow RTS-CE's own instructions, with the controller's SW1 button and a USB cable.

`install_grblhal()` in [`comm/controllers/firmware.py`](../comm/controllers/firmware.py) can do it without
the button, with the small program in [`tools/dfu-jump/`](../tools/dfu-jump/). No screen in gDeck
calls it, and that program hasn't run on a controller since its last change.

## Go back to stock

Stock RTS-X can't talk to a controller that runs grblHAL, so put the stock firmware back before you
start it. Hold SW1 while you power up the controller, and write the backup to address `0x08000000` over
USB from a computer. `restore_stock()` in `comm/controllers/firmware.py` does the same from the
touchscreen computer.
