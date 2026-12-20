# The Mistral 5 Nano lane's engine image: Mistral's vLLM fork, patched for the GB10's sm_121, in a
# venv on top of the pinned base image's own torch and FlashInfer.
#
# Built by lanes/install-mistral-5-nano.sh (its step 3/6), never by hand: every argument it needs,
# the base image, the fork's commit and the precompiled kernels' commit, comes from the pins there, so
# this file names no version of anything. It is what the community recipe's install.sh does in a
# long-lived container (tonyd2wild/Mistral5-NemoChonk-Nano-DGX-Spark, Apache-2.0; its patches are
# vendored beside this file and pinned by sha256), done once, in a layer, so the host keeps nothing:
# the lane's unit runs vllm serve out of this image the way the Qwen3.8 Flash-Next FP4-Local lane's
# unit runs it out of its own pinned image, and nothing about git, pip or a venv is left on the box.
#
# WHY A VENV ON THE IMAGE'S PACKAGES rather than a pip install into it: the fork wants torch 2.14.0 and
# FlashInfer 0.7.6.post1 with its sm121a JIT cache for aarch64, which the base has exactly, and
# constraints.txt pins them so pip leaves them alone. Nothing is compiled: the fork goes in editable on
# the precompiled aarch64 CUDA 13.2 kernels the model card pins, whose _C carries sm_120 SASS, which
# runs on sm_121.
#
# WHY THE CHECKOUT AND ITS GIT LIVES HERE AND NOT ON THE HOST: git reads safe.directory from the system
# and global configs only, never from the checkout's own, and the uid a container sees for a host
# checkout is the daemon's, not yours. The recipe gets away with it because it sets the exception once
# in the long-lived container it reuses; a lane that assembles the engine in one-shot containers gets
# "detected dubious ownership in repository at /work/src" from the second one (found installing on the
# box, 2026-12-19). Here the root that clones, patches and reads the checkout is one root in one layer.

ARG BASE
FROM ${BASE}

ARG FORK_URL
ARG FORK_COMMIT
ARG PRECOMPILED_COMMIT

COPY all_patches.diff constraints.txt /opt/qwen38/

RUN set -eux; \
    git clone "${FORK_URL}" /src; \
    git -C /src checkout "${FORK_COMMIT}"; \
    git -C /src apply --stat /opt/qwen38/all_patches.diff; \
    git -C /src apply /opt/qwen38/all_patches.diff; \
    if command -v uv >/dev/null 2>&1; then \
      uv venv --seed --system-site-packages --python /usr/bin/python3 /venv; \
    else \
      python3 -m venv --system-site-packages /venv; \
    fi; \
    export VLLM_USE_PRECOMPILED=1 \
           VLLM_PRECOMPILED_WHEEL_COMMIT="${PRECOMPILED_COMMIT}" \
           VLLM_MAIN_CUDA_VERSION=13.2; \
    /venv/bin/pip install --no-cache-dir "setuptools>=78.1.1,<81.0.0" "setuptools-rust>=1.9.0,<1.14" "setuptools-scm>=8"; \
    /venv/bin/pip install --no-cache-dir -e /src --no-build-isolation -c /opt/qwen38/constraints.txt; \
    # the check in the environment the unit gives the engine, not in the build's own: PYTHONPATH is
    # what makes the fork win over the image's vLLM (the recipe's fourth note), and a precompiled
    # install can leave a vllm of its own in site-packages, so the check has to be of the engine the
    # lane boots, not of the build. `vllm --version` is not checked here: a build container sees no
    # GPU, and vLLM refuses to infer a device type without one (its own RuntimeError, measured
    # building on the box, 2026-12-20). The installer runs the CLI after the build, with the GPU.
    env PYTHONPATH=/src VLLM_PLUGINS= /venv/bin/python -c "import os, vllm; p = os.path.dirname(vllm.__file__); assert p == '/src/vllm', p; print('vllm', vllm.__version__, 'from', p)"; \
    /venv/bin/python -c "import glob; so = sorted(glob.glob('/src/vllm/_C*.so') + glob.glob('/src/vllm/_moe_C*.so')); print('the compiled kernels it runs on:', so); assert so, 'the precompiled install left no vllm._C in the checkout: nothing to serve with'"; \
    rm -rf /root/.cache/pip /var/lib/apt/lists/*

# The fork, not the image's own vLLM: PYTHONPATH is the fork's tree, which an editable install still
# needs to win over the image's package (the recipe's fourth note), and the image's vllm-omni and
# LMCache plugins are turned off, which is its fifth. PATH puts the venv first so the vllm the unit
# names is the venv's.
ENV PYTHONPATH=/src \
    VLLM_PLUGINS= \
    PATH=/venv/bin:/usr/local/cuda/bin:/usr/local/nvidia/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

# The base has none, and the house's units all say the command themselves: named here it would be
# impossible to run anything else in the image, which is what a lane's proof and a fix do.
ENTRYPOINT []
CMD []
