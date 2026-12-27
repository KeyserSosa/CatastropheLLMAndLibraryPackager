# LocalLLM card (micro SD or USB)

One card that does two jobs:
1. **Boots a PC** (ideally with an NVIDIA RTX graphics card) into Ubuntu with the offline AI chat,
   library and coding tools ready. Nothing is installed on the PC's own drives.
2. **Works as a normal disk** on a Mac, Windows or Linux computer: everything is in an exFAT area
   called `LOCALLLM`, so you can install from it or copy the library off it.

## What you need: choosing a drive (as of December 2026)
**Get a 1 TB portable USB SSD.** It's the best fit for both carrying LocalLLM around and booting a PC from it.

| What you need | Why |
|---|---|
| **1 TB** (not 512 GB) | Today's set is ~440-455 GB (system ~34 GB, library ~320 GB, software ~35-50 GB, models ~50 GB). 512 GB fits with little room to grow; 1 TB leaves room for updates and bigger models. |
| **Portable SSD, ~1,000 MB/s, USB-C** | ~10x faster than a micro SD card in practice: a 19 GB AI model loads in ~20 s instead of 3-4 min; booting and the first chat start are much quicker. |
| Standard **10 Gbps USB 3.2 Gen 2** is enough | Most PCs' USB ports run at 10 Gbps, so faster "2,000" or "4,000 MB/s" drives (USB 3.2 2x2, USB4) usually run at the same ~1,000 MB/s. They only pay off on USB4/Thunderbolt ports (like a recent Mac). |

**Good examples** (all ~1,000 MB/s, 1 TB; prices seen in December 2026, which moved a lot this year because of a flash-memory shortage):
- Crucial X9 Pro 1 TB (model CT1000X9PROSSD9): ~$120-170; water/dust resistant, 5-year warranty.
- SanDisk 1 TB Portable SSD (the ~1,000 MB/s model): ~$160.
- Lexar SL300 1 TB: ~$155.
- Samsung T7 1 TB: ~$180-230.

**Skip:** "portable drive" models rated ~600 MB/s (easy to confuse with the SSDs above); spinning hard drives (far too slow
for booting); the expensive USB4 drives (e.g. Samsung P7) unless your PCs have USB4/Thunderbolt ports.

**If it must be a micro SD card:** get an **A2**-rated card from a known brand (e.g. SanDisk Extreme 512 GB, ~$120), not A1.
Use it in a USB 3 reader. Ignore "180-280 MB/s" claims: those need the brand's own reader; in ordinary readers almost every
card runs at ~90-100 MB/s. Avoid FAT32 sticks/cards (they can't hold files over 4 GB).

**Before using any new drive:** check it really has its full capacity (cheap fakes report more space than they have): the free tools
F3 (Mac/Linux) or H2testw (Windows) test this. Then, in the control panel, *Setup > LocalLLM drive*: **Erase a drive as exFAT…**
and **Copy here** (carry/install), or **Build** + **Write a boot drive** (boot a PC).

**Booting from it:** plug it into a fast port (USB-C or blue USB 3, ideally marked 10 Gbps), press the PC's boot-menu key at power-on
(F12/F11/F8/Esc) and pick "UEFI: <drive name>". Turn off Secure Boot if the PC refuses. Macs can't boot it, but can read and update it.

The PC: 64-bit (x86-64), UEFI boot (any PC from the last ~10 years). NVIDIA RTX 20-series or newer
for fast AI (older or no NVIDIA still works, slowly, with smaller models).

## Steps
1. **Build the system image** (once, and again when you want a newer Ubuntu/driver):
   - Mac: install Docker Desktop (or OrbStack), then `bash bootcard/build-in-docker.sh`
     (Apple Silicon emulates a PC here: 1-3 hours).
   - Linux: `sudo bash bootcard/build-image.sh`
   - Result: `bootcard/out/LocalLLM-bootcard-<date>.img.gz` (~6-8 GB).
2. **Write the card**: control panel > Setup > *Write card…*, or `bash make-card.sh`.
   It lists removable disks, asks you to type ERASE, writes the system, adds the exFAT area over the
   rest of the card, and copies LocalLLM, your library, documents, software and AI models
   (the ones that fit RTX cards: the 30B models for 24 GB cards, 8B/7B for 8-12 GB cards; any that
   aren't on this computer yet are downloaded first).
3. **Boot a PC**: plug it in, open the PC's boot menu (F12 / F11 / F8 / Esc at power-on), choose the
   "UEFI: ..." USB/card entry. It signs in as `localllm` (password `localllm`) and opens the chat.
   - If the PC refuses to boot it: turn off Secure Boot in the firmware settings (the image uses
     Ubuntu's signed boot loader, but NVIDIA's driver module isn't always accepted).
   - Black screen? Pick "LocalLLM (safe graphics)" in the boot menu.
4. **Update later**: plug the card into your Mac, control panel > Setup > *Update card* (copies only
   new or changed files). Or `bash core/run.sh card-update`.

You can also write the image with Raspberry Pi Imager ("Use custom") or balenaEtcher: the card then
creates its exFAT area on first boot, and you fill it with *Update card*.

## Just copying (no boot)
Control panel > Setup > *Copy everything onto a drive* copies LocalLLM, the library, documents,
software and models onto any plugged-in drive without erasing it (or `bash core/run.sh copy-to-drive
/Volumes/NAME`). The drive must be exFAT, APFS or another format that holds big files (not FAT32;
*Erase a drive as exFAT…* fixes that). Use exFAT if PCs should read it too.

## Install from the card on another computer
Mac / Linux: copy `LOCALLLM/LocalLLM` to the computer, run `bash install.sh --no-library` there
(needs internet for the apps), then `bash core/run.sh import-from /path/to/LOCALLLM` to copy the
library, documents, software and models instead of downloading them.

## How the card is laid out
| Partition | Format | What |
|---|---|---|
| 1 `LLMBOOT` | FAT32, 512 MB | UEFI boot (Ubuntu's signed shim + GRUB) |
| 2 `localllm-root` | ext4, 32 GB | Ubuntu 24.04, GNOME, NVIDIA driver, Ollama, the chat app (pre-downloaded), OpenCode, kiwix-serve, Firefox |
| 3 `LOCALLLM` | exFAT, what's needed + room to grow | `LocalLLM/` (this folder incl. library, documents, software) and `models/` (Ollama). Readable on Mac/Windows/Linux. |
| 4 `localllm-work` | ext4, all the rest | When booted: your home folder, so **`~/Projects`**, the AI workspace, chat history, Python/npm caches and anything you build have all the spare space. Made on first boot. Only Linux can read it. |

When booted, per-computer state (chat history, workspace, logs) lives in the home folder
(`LOCALLLM_STATE=/home/localllm/.localllm`), on the work area, because exFAT can't hold Linux
permissions or links (which projects, git and Python environments need).

**Space split:** the shared exFAT area gets what LocalLLM needs plus 25% and 50 GB to grow; the rest
becomes the work area. On a 1 TB drive with today's set that's roughly 610 GB shared + 285 GB work
area. On a 512 GB drive everything goes to the shared area, so projects use the system area (~15 GB
free). Choose a different split with `bash make-card.sh --data-gb 500`. If the card was written with
another tool, the first boot splits the free space 70% shared / 30% work area.
At each start the card picks the installed models that fit the PC's graphics card.

## Notes and limits
- Chats made while booted from the card stay on the card (Linux partition), not on your Mac.
- Booting from a micro SD is slower than an SSD (first start of the chat: a few minutes).
- The image builder is a script: building it needs internet (Ubuntu, NVIDIA, Ollama, the chat app).
