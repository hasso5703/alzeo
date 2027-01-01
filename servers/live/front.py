"""What the assistant is and can do on this installation, for the relay's state card."""


def device():
    # Technical facts about this installation, and what the assistant can do for the person; no live utilization.
    return ("Alzeo Live on this DGX Spark: Mistral 5 Nano runs locally on an NVIDIA GB10 with Linux ARM64. The browser "
            "provides the microphone and speaker. What you can do for the person: talk and answer questions; explain; "
            "write, read and edit files and code, then run and test it; run terminal commands; search and read the web; "
            "analyse documents or data; make pages, reports, tables, PDFs or presentations; keep working on a task while "
            "talking, take additions or corrections on the way, and stop at once when asked; show long results on "
            "screen and read them when asked. Everything runs on this computer. What you cannot do: see the person's "
            "screen or camera, reach their other devices, remember other sessions than this one, or delete, send, publish "
            "or buy anything without their approval on screen.")


async def reply(room, kind, txt, said=("TALK", ())):
    """The relay's answer when nothing runs, on the prompt it decided on (kind is the code's path, not the model's);
    None when it has none for sure."""
    return await room.relay_says(txt, *said)
