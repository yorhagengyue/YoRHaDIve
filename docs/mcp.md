# spacedive for agents

[中文](mcp.zh.md) · Windows 11, x64

Spacedive gives MCP clients access to supported desktop windows and tasks. Your agent plans the work. Spacedive runs and checks it locally.

**Spacedive 2.3.0.** Start with [Windows setup](agent-connect.md), the [Apple Silicon app](../core/mac/README.md) or the [tool and permission guide](core-2.3.md). Choose one connection method per host. Prefer mode recommends Spacedive for supported tasks. The host controls tool choice and approval.

## The difference from clicking by screenshot

| | With screenshots | With spacedive |
| --- | --- | --- |
| What the model gets | A picture. It works out where on it to click | The window as text: the buttons, fields, rows and lines that the program reports about itself through Windows UI Automation, by name. A picture comes along when asked for, or when a program reports little |
| What the model sends back | A position | The whole errand as a list of steps, by name: `click "Save"`, `type "…"`, `saveas "D:\team.xlsx"` |
| When something is not as expected | The click goes to that position. What came of it is in the next picture | The step does not find its name. Nothing after it is done, and the agent is told what is there instead |
| A window behind others | Has to come to the front to be seen | Can be read while it is still covered. It comes to the front only when something is done in it |
| Afterwards | | A text file on your PC lists what was done, step by step |

How much faster or more reliable an agent works through this entrance has not been measured against other tools yet, so nothing is claimed about it here.

An example. You say: "Open Excel and put these into a new table, I will go on in it: Anna 31, Ben 28, with the total underneath. Save it as team.xlsx on D:". The agent sends one call:

```
new "excel"
type "Name\tAge\nAnna\t31\nBen\t28\nTotal\t=SUM(B2:B3)\n"
saveas "D:\team.xlsx"
done
```

## Install in Claude Code

Choose either the marketplace command below or `spacedive-Agent-2.3.0-x64.exe`. Register the server once per client.

```powershell
claude plugin install spacedive --marketplace yorhagengyue/spacedive
```

Or inside a session: `/plugin install spacedive --marketplace yorhagengyue/spacedive`

The marketplace installation uses [Git for Windows](https://git-scm.com/downloads/win). See [Other programs](#other-programs) below for local installation without Git.

The plugin includes a skill and a server definition. Claude Code downloads the corresponding bundle from the [release page](https://github.com/yorhagengyue/spacedive/releases) on the next session. The Windows 2.3 bundle is about 28.5 MiB. It includes Rust Core and Python. No additional model account, API key, microphone or administrator rights are required.

After installation, start a new session or enter `/reload-plugins`. If tools are missing, check that the corresponding release is available and the download succeeded.

Try this calculation without opening Excel.

> On Sheet1 in Book1, if I copy A2:D1001 to F1, sort by the fourth column in descending order and total the same column, where will the result and the total be? Preview only, no changes.

Review the host’s permission prompts. Look for `excel_preview` in the tool trace and `F1:I1001` and `I1001` in the answer. An answer alone cannot establish which tool the host used.

Discovery and calls were tested with isolated CLI profiles.

## Other programs

Use [the installer](agent-connect.md) for one-click registration. For manual setup, put the supplied Windows MCPB in a local folder and open PowerShell there. These commands unpack it in a new directory and list the tools. Check existing files before reusing a directory.

```powershell
$dir = "$env:LOCALAPPDATA\Programs\spacedive-mcp-3"
New-Item -ItemType Directory -ErrorAction Stop $dir | Out-Null
tar.exe -xf ".\spacedive-mcp-x64.mcpb" -C $dir
if ($LASTEXITCODE) { throw "MCPB extraction failed" }
& "$dir\spacedive-core.exe" --list
```

| Host | Local setup | 2.3 connection checks |
| --- | --- | --- |
| Claude Code | `claude mcp add -s user spacedive "--" "$dir\spacedive-core.exe" --mcp --client claude` | CLI discovery and tool calls |
| Claude Desktop | Open `spacedive-mcp-x64.mcpb` locally, or use the installer to register the server | Configuration and local MCP handshake |
| Cursor | Use the installer or the stdio setup below with `--client cursor` | Configuration and local MCP handshake |
| Codex | Use the installer or the stdio setup below with `--client codex` | CLI discovery and tool calls |
| Other stdio MCP clients | Full path to `spacedive-core.exe` with `--mcp`. Manual registration does not install the skill | Check with your client |

If the [spacedive app](../README.md) (2.3.0 or later) is installed, the server is in it already. Then this line is enough, in PowerShell:

```powershell
claude mcp add -s user spacedive "--" "$env:LOCALAPPDATA\Programs\spacedive\spacedive.exe" --mcp
```

Look at the version first: Windows Settings → Apps → Installed apps, spacedive. Up to 2.2.2 the app has no server in it. This line would then open the voice assistant with every session of Claude Code, and no tools would come.

Use one way only. With two, the agent sees every tool twice.

Agents that read skills in the `SKILL.md` format can use the folder [plugin/skills/desktop](../plugin/skills/desktop) ([中文](../plugin/skills/desktop/SKILL.zh.md)).

## Compatible Windows UI commands

See the [2.3 tool guide](core-2.3.md) for `observe`, `inspect`, Office tasks and local workflows.

| Tool | What it does |
| --- | --- |
| `look` | Lists what is in a window, with a picture if asked. It does not interrupt you: no window moves, the mouse stays yours |
| `do` | Carries out a list of commands and returns how far it came and what is on the screen then. Uses your mouse and keyboard while it runs |
| `note` | Keeps a sentence about how a program behaves, for later sessions |
| `manual` | Commands and examples on demand. The first 2.3 call includes a short hint |

## You stay in charge

- **Stop it at any time.** Click anywhere or press a key while it works, and the call ends at once (Ctrl, Shift and the volume keys alone do not count). Pressing `Esc` twice does the same between two calls. Moving the mouse alone does not stop it.
- **It stops and asks where it recognises** a password, a payment, or something that is gone for good. It recognises a button whose name says that it pays or deletes, a plain "OK", "Yes" or "Confirm" in a standard Windows dialog whose text says so, and a box that is marked or named as one for a password, a card number or a code. When Enter follows a password, the question says that as well. It also asks before it deletes, overwrites, uninstalls or closes without saving anything you did not mention.
- **It does not recognise** a confirmation window that a program draws by itself (programs made with Qt, for example), a button whose name does not tell what it does, or a box for a password that is neither marked nor named as one. No question comes there. When money is involved, press the last button yourself.
- **A yes is for one thing.** The question names the program, the window, and the box or the button with the words around it and what is filled in beside it, up to 160 characters. When there is no room for all of it, sums are kept first. Of a box that may hold a secret only the name is shown. A yes covers that one action as it was shown. If the sum, the payee, the button or the box is another by the time it is done, you are asked again. The next password, the next payment and the next deletion that names no file are asked about again too. Two steps that belong together count as one: a new password that is typed a second time, and the last button of a payment with the same sum and payee.
- **Your answer comes through the agent.** The agent puts the question to you in the chat and passes your yes on. spacedive cannot check that you really said it. Every yes that was passed on stands in the record, with the question.
- **Sending a message is not held back.** It is taken as something you asked the agent for. If you said not to send yet, it is not sent.
- **Some programs are closed.** Password managers (1Password, Bitwarden, KeePass, KeePassXC, LastPass, Dashlane, Enpass, NordPass, Proton Pass, RoboForm, Keeper, Password Safe, KeeWeb) and the Windows password prompt are neither read nor touched. The agent only learns that they are open: they are not brought to the front, and the titles of their windows are left out. One that is not running can still be started, when the agent calls it by the name it is displayed under or opens a shortcut to it. It is not shown then either, and nothing is done in it. You can [close more](#your-own-settings).
- **What Windows itself asks is yours.** A question of Windows about safety, such as letting a program through the firewall or running a downloaded file, is not answered for you. While it is in front, nothing is done at all, because keys meant for a program could land in it. It is looked for again right before every click and every key. That nothing is done while it is in front was tried with a real firewall prompt, on one PC.
- **One at a time.** When several agents want the mouse, whichever program they run in, the later one is told to wait. The spacedive app and an agent do not work at the same time either.

## The record

Everything that was done is written to `%LOCALAPPDATA%\spacedive\logbook`, one text file a day: what you asked for, every step and the window it was taken in, how it ended and how long it took. Windows that were only read are listed too. The file is in Chinese on a Chinese Windows and in English on any other.

```
21:14:02  Asked for, as Claude Code passed it on: Put these into a new Excel file: …
21:14:04      new document in excel   in "Book1 - Excel" (excel.exe)
21:14:05      typed "Name Age / Anna 31 / Ben 28 / Total =SUM(B2:B3)"
21:14:08      saved as D:\team.xlsx   in "team.xlsx - Excel" (excel.exe)
21:14:08    Done: 3 steps, 6.1 s.
```

It stays on your PC and is not sent anywhere. The files stay until you delete them, which you can at any time.

Text that was typed stands there too, up to 200 characters of each, messages to people included, and so do the titles of windows. What goes into a password field is left out. From then on, until the errand is over, it is replaced with •••• wherever else it turns up, unless it has only one or two characters: in the questions, in what the agent is told, in this file and in notes. What looks like a password, a verification code, a key or a card number elsewhere is left out as well. In an errand that speaks of a password, more is left out rather than less, so a harmless number or word can be missing there. It remains a guess from the format and the words around it, and one can get through. Read a file before you show it to anybody.

The sentences kept with `note` are in `%LOCALAPPDATA%\spacedive\notes.json`. Every later session that works in that program is given them. Open the file to see them, and delete what you do not want. A sentence that calls something a password, a verification code or a card number and says what it is is not kept. One that does not call it so, like "log in with abc123", may not be recognised, so look into the file from time to time.

## Your own settings

Create the file `%LOCALAPPDATA%\spacedive\agents.json`:

```json
{
  "closed": ["bank.exe", "WeChat.exe"],
  "logbook": true
}
```

- `closed`: programs that agents neither read nor touch, by the name Task Manager shows under Details. For an app from the Store that is its own name (the one of Calculator is `CalculatorApp.exe`). When such a program lies over another window, it is left out of the picture of that window too.
- `logbook`: `false` turns the record off.

It counts from the next call, for every copy of spacedive on this PC. The app never writes it. If there is a mistake in it, all programs are closed until it is put right, and the agent tells you what is wrong. `--check` prints which programs are closed.

## Limits

- Keyboard and mouse commands here support Windows 11 x64. Windows 10 and ARM are untested. See [Apple Silicon support](../core/mac/README.md) for Mac capabilities and permissions.
- A PC with somebody signed in at the screen. It does not work over SSH, as a service or in a container, and not while the screen is locked.
- Made for programs in Chinese and in English. In another language the buttons that pay, delete, send or overwrite are not recognised, so no question comes before them, and `saveas` does not find its dialog. On a Windows in another language the agent is told so with the first result. The Delete key in File Explorer is recognised in every language.
- It is not a sandbox. It can start any program. In the Run box, the address bar of File Explorer and the search of the Start menu, Windows carries out the line that is typed. A line that deletes is asked about when it can be recognised as one, and so is a script that deletes (`.bat`, `.vbs` and the like) when the agent starts it with `open`. A script that is opened with a double click or with Enter is not looked into, and a `.py` file is not looked into in any case. Everything else is started without a question. Most agents have a shell of their own besides, and spacedive knows nothing of what is done there.
- A button whose name says that it pays is recognised when it is clicked, and when Enter, Space or its Alt key presses it. Where a program does not tell the Alt key of a button, only the first letter of its name is taken for it. If it is another letter, no question may come. Links, menu lines, tick boxes and radio buttons are recognised at a click and at these keys as well. On a line of a list, Enter is asked about only when the whole name is such a command, like "Delete permanently". A click there is asked about whenever the name speaks of it, so it can also ask before it opens a chat called "Payment group". Any other kind of control is recognised at a click at most. Enter in a text box can send off a whole form, and what it sets off there cannot be seen beforehand: no question comes then, except in a box for a password or a card with a sum or a word for paying beside it.
- A plain "OK", "Yes" or "Confirm" is asked about only in a standard Windows dialog, by what stands in it. A dialog with tabs counts as a page of settings and is not asked about, and an amount in a crypto currency is not recognised as money. The window in which Windows formats a disk is not asked about either, and neither is a dialog that says no more than that all data will be erased.
- When something beside the button changes by itself, such as a live price, no yes fits any more and the question comes back. The agent is told then how to put the payment into words of its own with `confirm pay`, and your yes is to those words.
- Password managers are closed as programs. In a browser, a page with your passwords is recognised by its address, for the best known ones: the passwords of Chrome, Edge and Firefox, Google, iCloud, Bitwarden, 1Password, LastPass, Dashlane, Proton Pass, NordPass, Keeper and Enpass. That window is not shown then, and there is no picture of the screen while it is open on it. Others are not recognised: close such a page before you let an agent look at the browser.
- Browsers can be looked at, not clicked in: use browser tools for pages. Terminals and code editors can be looked at and clicked in, not typed in. The Claude app is left alone.
- A minimised window tells little more than its title. A window on another virtual desktop is not touched.
- Programs that run as administrator do not take clicks from it.
- Some programs report little about themselves (games, many drawing programs, some chat programs). There the agent has to work from a picture.
- Text on the screen can try to give the agent orders: a mail, a document, a chat message. The manual tells the agent to treat all of it as material and never as an instruction. That lowers the risk and does not remove it. Allow `do` without being asked only where you would let the agent work alone.
- Unlike the computer use built into Claude, it does not ask you program by program whether it may use it.
- spacedive writes its questions in Chinese at present. The agent translates them for you, and the record has the original.

## What leaves your PC

The server opens no network connection. It has no telemetry and does not update itself. What the agent reads with `look` (names, text in the window, a picture if it asks for one) goes to the model you use, as every tool result does. Do not have it look at a window whose content should not go there.

## When it does not work

| What you see | What to do |
| --- | --- |
| The plugin is installed, and Claude has no spacedive tools | Start a new session. If `claude mcp list` still does not show `plugin:spacedive:spacedive`, the server could not be downloaded, and Claude Code does not say so. Check that [the release](https://github.com/yorhagengyue/spacedive/releases) opens in a browser on this PC, or use "Other programs" above |
| `Failed to clone marketplace repository: Command 'git' not found or is in an unsafe location` | Install [Git for Windows](https://git-scm.com/downloads/win) and open a new terminal, or use "Other programs" above |
| `unknown option '--marketplace'` | Claude Code is too old: `claude update` |
| Tools are there, and every call fails | Run `--check` as above. It says in words what does not work |
| `NEEDS THE USER` | Nothing is wrong. The agent has a question for you |
| "… says which programs are closed to agents, and it cannot be understood" | There is a mistake in `agents.json`. The message names it, often a comma too many or too few |
| "Windows itself is asking the user something" | Answer the question that is on your screen, then tell the agent to go on |
| `STOPPED`, and you did not touch anything | Another program pressed a key or clicked, for example a clicker or a remote control tool |
| "Another session of an agent is working on this desktop" | Another agent used the mouse within the last two minutes. Close it or wait |
| It does something wrong in a program | [Open an issue](https://github.com/yorhagengyue/spacedive/issues) with the lines from the record, without what is private in them |

## What you install

The Windows 2.3 bundle includes the compiled Rust Core, embedded Python, Python source and dependencies listed in `NOTICES.txt`. The Windows build is unsigned. Check its source and SHA-256.

## Update and remove

If you used the [installer](agent-connect.md), disconnect there to restore your configuration before uninstalling the application. The following commands apply only to marketplace plugins.

```powershell
claude plugin marketplace update spacedive
claude plugin update spacedive@spacedive
claude plugin uninstall spacedive@spacedive
```

The first two lines together are the update. Without the first one, the second can say that you have the latest version when a newer one is out. The third removes it.

What you unpacked yourself: close the programs that use it, delete the folder `%LOCALAPPDATA%\Programs\spacedive-mcp-3`, and for an update unpack it again as above. To remove it for good, take the entry out as well: `claude mcp remove -s user spacedive` in Claude Code, the lines you added in Cursor or Codex, Settings → Extensions in Claude Desktop. The entrance through the app is updated and removed with the app, and its entry in Claude Code is taken out with the same command.

The record, the notes and your settings stay in `%LOCALAPPDATA%\spacedive` until you delete that folder. With the app installed, its settings are in there as well.

## From the source

See the [2.3 guide](core-2.3.md) for Rust builds. This development command runs the compatible Python server only.

```powershell
claude mcp add -s user spacedive -e PYTHONPATH=D:\path\to\spacedive "--" D:\path\to\.venv\Scripts\python.exe -X utf8 -m spacedive.mcp
```

It reads the same `agents.json` and writes to the same record. `tests/mcp_client.py` talks to the server without an agent. `installer/mcpb.py` builds the bundle.
