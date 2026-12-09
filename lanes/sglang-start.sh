# shellcheck shell=bash
# sglang-start.sh : sourced, not run, by the image's own entrypoint before it runs the server: NVIDIA's
# nvidia_entrypoint.sh, the entrypoint of the lmsysorg/sglang images, sources each /opt/nvidia/entrypoint.d/*.sh, then
# execs the command, and the Qwen SGLang lanes' units mount this file there, read-only, from the config folder. It runs
# the repository's fixes to the image's code (sglang-start.py, which the units mount at /opt/alzeo), which say what
# they did on one line of the lane's journal. Sourced in the entrypoint's own shell: no exit, no set, no variable of
# its, so that the entrypoint goes on as it would without it, and a fix that cannot run leaves the server to start as
# the image has it. Nothing here is executed from the config folder: bash reads this file and python3 reads the other,
# whatever that folder's mount allows. python3 with no -I, as the server runs: it finds the sglang the server imports,
# and the script's folder, the first on its path, holds the script alone.
python3 /opt/alzeo/sglang-start.py \
  || echo "sglang-start: the <image> fix was NOT made (python3 /opt/alzeo/sglang-start.py failed); the server starts as the image has it"
