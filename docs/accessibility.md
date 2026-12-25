# Accessibility

What the cockpit and these pages do for a reader who uses a screen reader or the keyboard alone, what is known not to
work yet, and how to report a barrier. A barrier is a bug, and is reported like one.

## The cockpit

Since v1.64.0 every view of the cockpit was audited with Chrome's accessibility tree and with the keyboard alone, and
each barrier found was fixed with a test that fails without the fix (`dashboard/tests/test_a11y_page.py`); the
[CHANGELOG](../CHANGELOG.md) of v1.64.0 lists them. What the page does now:

- **Every task can be done from the keyboard.** The file pickers of Transcription, OCR and Image's edit mode are in
  the Tab order, say what they take, and show the focus on their zone; Video's keyframe pickers say which frame. Image's
  and Video's choices are radio groups the arrow keys move, one Tab stop each. A "Skip to content" link is the first
  thing the keyboard meets, and a focused control is outlined.
- **A switch of view is said.** The focus goes to the view's heading, the page's title names the view first
  ("Library · Qwen3.8 27B, ready · Alzeo"), and the rail's buttons read their badge ("Lanes", then "failed").
- **The confirmation sheet is read whole, and safe.** Its explanation, warnings and command are read as it opens; what
  cannot be undone opens on Cancel; the page behind the sheet, the menu and the image viewer is inert.
- **Every control says what it is and what it acts on.** Now's lane cards are buttons; a job's state is in words, not
  in its lamp's colour alone; a "Journal", a "Log", a "Download", a "Download .csv", a "Remove" or a "Start at boot"
  says which lane, job, target, table or question it acts on, its visible words first; Decide's questions are groups
  named by their number and kind. Each Delete of the Library sits in the last cell of its row (v1.63.5).
- **What starts with the box is a state, read as one.** Each lane's "Start at boot" is a checkbox on its card, in
  reach whether the card is open or not (it was a button under More, which a closed card took out of the page), named
  after its lane and read checked or not. On Now, "At boot" is a group of radio buttons, "No lane" first, with one Tab
  stop on the lane the box starts: the arrow keys move over the choices and ask nothing, the Tab stop going with the
  focus, and Enter or Space asks for the one in focus. A press opens the confirmation sheet and changes nothing by itself.
- **A result is reached and said.** The place where a result appears takes the focus, a line says the task started and
  another what is ready ("2 images ready, 1024 by 1024, in 7.5 s."). OCR says a line per page read, five seconds apart
  at most. A list drawn again gives the focus back to the control that held it.
- **A button that cannot run says why.** Generate, Generate video, Transcribe and Ask stay in the Tab order when they
  cannot run, their reason as their description, and a press says the reason; the Library's Scan, Check and Load keep
  the focus while they work.
- **Forms, images, the Agent and the sign-in page.** A form's problem is tied to the field it is about. The images made
  are buttons named by their prompt, and the thumbnails say what a press does. The Agent's fullscreen makes the page
  behind it inert, its frame is named, and the way back is said. The sign-in page has a heading in a main landmark, and
  its error is tied to the key field.
- **The installer in plain text.** With `NO_COLOR` set (any value but empty, as no-color.org says), the installer and
  every script it runs write words alone: no color code, no drawn mark ("──", "▶", "✅"), and on a terminal `docker pull
  --quiet` and Hugging Face's progress bars off, so nothing is drawn again in place, line over line: `curl -fsSL
  https://get.alzeo.ai | NO_COLOR=1 bash` (v1.66.1).
- **Signing in, simply.** A code of eight digits signs in in place of the key of 48 characters, in a field of its own
  whose digits a screen reader says: the end of an install says one, and `./dashboard/cockpit-code.py` in the install's
  folder (`~/dgx-spark-qwen38` by default) gives another on the box, valid once within 10 minutes.
  "Keep me signed in on this browser for 30 days" spares the sign-in at each start of the browser, and Settings has
  "Sign out on every browser" for a browser you no longer have, asked first in a window that opens on Cancel.
- **What is said, said once.** An error is said once and at once, any other message once and politely; headings do not
  skip a level; drawings are hidden from a screen reader, tables are named, the charts say their readings in words, and a
  transcript carries its language. On a phone, the tables keep their column names for a screen reader.
- **Notifications.** Every notice the line at the top of the page has shown is kept on the Notifications page (in
  Maintain, above Library), each a heading with its words, with Read, Star and Pin on each and the unread count on its
  rail entry.
- **Motion and colour.** The page is in English (`lang="en"`). A browser that asks for reduced motion gets no animation
  or transition beyond a pulse that says work is under way, and in forced colours (Windows' contrast themes) the
  decorative backdrop is not drawn.

## These pages

The README and every page of `docs/`:

- every table has a name in each of its header cells, so a screen reader says what a column holds;
- every image has a text that says what it shows; the README's animated tour has a still frame for a browser that
  asks for reduced motion, and the 49-second tour a text of what each scene shows, under it;
- the drawing of the stack in [the stack at a glance](architecture.md) comes after its text equivalent;
- no heading carries an emoji, and a link says where it goes ("pull request #55", not "#55");
- a command to copy is one to a line, in a block of its own.

`tests/test_docs_access.py` holds the first four for the README and `docs/`, and `tests/test_docs_links.py` holds
every relative link and every anchor the README's headings ever had.

## What does not work yet

- **The Agent tab frames opencode's own web interface**, a third party's program: what it offers a screen reader and
  the keyboard inside its frame is opencode's, not this project's. The cockpit names the frame and keeps the way back
  reachable. opencode in a terminal (`oc` on the box) is the same agent without the frame
  ([opencode integration](opencode.md)).
- The 49-second tour is a video with no captions; the text under it in the README says what each scene shows.

## Report a barrier

Open [an issue with the Accessibility template](https://github.com/hasso5703/alzeo/issues/new?template=accessibility.md),
or start [a discussion](https://github.com/hasso5703/alzeo/discussions) if you are not sure it is one. Say:

- the page or the view (the cockpit's Lanes view, the README, docs/install.md...), and what you were doing;
- the screen reader and its version, or the keyboard alone;
- the browser and its version;
- the system (Windows, macOS, Linux, iOS, Android) and its version;
- what you heard, or what you could not reach, and what you expected.

A change to the cockpit or to these pages keeps them usable by the keyboard and a screen reader
([CONTRIBUTING.md](../CONTRIBUTING.md)).

[Back to the documentation index](README.md)
