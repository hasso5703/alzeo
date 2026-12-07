"""Text lanes that can start, for the tests of the boot a side lane's uninstall gives back (lanes.sh
text_lane_back, text_lane_give_back): the image their unit or launcher runs is on the box, and the
checkpoint it serves is whole in the cache it mounts (text_lane_prepared). The empty units these tests
wrote before name neither: since v1.37.7 they are lanes that cannot start, and get no boot (review of
2026-10-21)."""
import pathlib

IMAGE = "lmsysorg/sglang@sha256:" + "e" * 64
# Bolt's, a local build named by its tag as install-nemotron.sh names it
BOLT_IMAGE = "qwen38-nemotron:vllm0.20.1-b12x1.5.1-" + "f" * 12
# the docker of a box that has those images and no other: a stub's first line, before the rest of it
DOCKER_HAS_IT = f'[ "$1 $2" = "image inspect" ] && {{ [ "$3" = "{IMAGE}" ] || [ "$3" = "{BOLT_IMAGE}" ]; exit; }}\n'


def _engine(hf, repo):
    return (f"  -v {hf}:/root/.cache/huggingface \\\n  {IMAGE} \\\n"
            f"  python3 -m sglang.launch_server \\\n    --model-path {repo} --tp-size 1\n")


def _snapshot(hf, repo):
    snap = pathlib.Path(hf) / "hub" / f"models--{repo.replace('/', '--')}" / "snapshots" / "main"
    snap.mkdir(parents=True, exist_ok=True)
    (snap / "model.safetensors").write_text("w")


def put_ready(units, cfg, hf, lanes):
    """The units of these text lanes ("27b", "flash", "qwen4-35b", "nemotron"), each one able to start: the 27B unit names the
    image and its checkpoint, the flash unit runs a launcher in cfg that does, and both checkpoints are
    whole in hf."""
    units, cfg = pathlib.Path(units), pathlib.Path(cfg)
    if "27b" in lanes:
        (units / "qwen38-sglang.service").write_text(
            "[Service]\nExecStart=/usr/bin/docker run --rm \\\n" + _engine(hf, "org/text-27b"))
        _snapshot(hf, "org/text-27b")
    if "flash" in lanes:
        (units / "qwen38-flash.service").write_text(f"[Service]\nExecStart=/bin/bash {cfg}/launch-flash.sh\n")
        (cfg / "launch-flash.sh").write_text("exec /usr/bin/docker run --rm \\\n" + _engine(hf, "org/text-flash"))
        _snapshot(hf, "org/text-flash")
    if "qwen4-35b" in lanes:
        # the Qwen4 35B-A3B lane, a text lane since v1.63.2: its unit names its image and checkpoint as the 27B's does
        (units / "qwen38-qwen4-35b.service").write_text(
            "[Service]\nExecStart=/usr/bin/docker run --rm \\\n" + _engine(hf, "org/text-qwen4"))
        _snapshot(hf, "org/text-qwen4")
    if "nemotron" in lanes:
        # Nemotron 3.5 Bolt, a text lane since v1.63.4: a vLLM unit as qwen38-nemotron.service.template writes it, read by
        # unit_needs: its image by its tag, its checkpoint first of its own line before its revision, its drafter
        (units / "qwen38-nemotron.service").write_text(
            "[Service]\nExecStart=/bin/bash -c '/usr/bin/docker run --rm --name qwen38-nemotron --gpus all \\\n"
            f"  -v {hf}:/root/.cache/huggingface \\\n  {BOLT_IMAGE} \\\n"
            "    org/text-bolt --revision main \\\n"
            "    --speculative-config.method dflash --speculative-config.model org/text-bolt-draft \\\n"
            "    --speculative-config.revision main --speculative-config.num_speculative_tokens 7'\n")
        _snapshot(hf, "org/text-bolt")
        _snapshot(hf, "org/text-bolt-draft")
