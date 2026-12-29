# Multi-Spark beta

<a id="multi-spark-beta-trial"></a>

**Alzeo v1.75.0 includes the Multi-Spark beta on the stable channel.** Anyone with
one Spark can try it. Multi-Spark starts in read-only mode. No separate branch is needed.

Run **Qwen on one Spark and Mistral 5 Nano on another** from one browser. Each box
runs one main text lane on its own GPU. Multi-Spark cannot split a model across GPUs.

We need volunteers with **2, 4 or 8 physical Sparks** to test links, model starts,
switches and recovery. So far we have tested simulated machines and paired proxies
on one host. [Share what you see](#share-a-trial-report), even with just one Spark.

<a id="1-install-the-same-build-on-each-spark"></a>

## Install or update Alzeo

Use the same stable release on every Spark. Run the command on each machine as the
usual Alzeo user, without `sudo`. If you tried the early build in a detached checkout,
[return to your branch first](#return-from-a-detached-checkout).

On a **new Spark**, check the [requirements and disk space](install.md#quickstart)
before running the installer.

```bash
curl -fsSL https://get.alzeo.ai | bash
```

To **update an existing installation**, pause client traffic, including requests from
other Sparks, and wait for jobs to finish. An update can restart the proxy. Run the
command from **Updates** in a terminal on that Spark. This example uses the default clone.

```bash
cd ~/dgx-spark-qwen38 && curl -fsSL https://raw.githubusercontent.com/hasso5703/alzeo/main/get.sh | bash
```

The updater remembers your channel. To return from edge to stable, replace `| bash`
with `| bash -s -- --stable`. If you previously disabled the cockpit, pass
`--with-cockpit` after `bash -s --`. Keep your usual [installer options](install.md).
Running `./install.sh` alone installs the code already in the clone.

Open the [cockpit](cockpit.md#installing-it-and-what-it-binds-to) at the URL the
installer prints. Check **Updates** for the installed version and **Now** for the
running model. Use **Lanes** on each box to load a model for the first time, finish
a pending update or repair a lane. Multi-Spark can only start installed text lanes.

## Try it on one Spark

Open **Multi-Spark**. Check **This Spark** and the local links, or choose **Check setup**
for a read-only report. To try switching, choose **Enable controls** and pick another
prepared text model on **This Spark**. [Review and apply the change](#review-and-apply-changes).
You can do this without pairing or setting up SSH.

<a id="2-connect-one-machine-at-a-time"></a>

<a id="connect-2-4-or-8-sparks"></a>

## Connect two to eight Sparks

Choose one Spark as the controller. Pair every other Spark with it in Alzeo.
For example, eight Sparks need seven pairs. Existing pairs appear automatically.
The cockpit reads up to eight direct peers and never follows their other pairs.

1. Give each Spark a unique name. Check it with
   `python3 ~/dgx-spark-qwen38/clients/pair.py identity`. Before pairing a new box,
   you can set its name with `python3 ~/dgx-spark-qwen38/clients/pair.py name spark2`.
   [Set up SSH](pair.md#before-you-start) so that you can sign in to each peer from
   the controller without a prompt. Allow TCP port 30002 in both directions on a
   trusted LAN, tailnet or [direct link](pair.md#before-you-start).
2. In **Multi-Spark** on the controller, choose **Pair a Spark**. This opens
   **Pair by address** under **Connect a Spark**. Enter the peer's IPv4 address,
   choose **Copy command** and run it in a terminal on the controller.
   The [pairing guide](pair.md#pair-the-boxes) covers custom paths, IPv6 and SSH users.
   Check `python3 ~/dgx-spark-qwen38/clients/pair.py status` after each addition.
   **Pairing enables shared routing in both directions. Controls stay off by default.**
3. Choose **Enable controls** in both cockpits. On the controller, choose **Request control**
   on the peer's card. Compare the eight characters in both cockpits. On the receiving
   Spark, choose **Allow control** only if the codes match and you trust everyone with
   access to the controller. Choose **Decline** for an unexpected request. Repeat for
   each peer.

A request lasts five minutes. If a peer is unavailable, check its version and controls,
then choose **Retry request** or **Withdraw request**. Approval works in one direction
for up to four hours or 256 changes. **Any signed-in operator of the controlling cockpit**
can request a switch, including an interruption. Restarting either cockpit requires
fresh approval. [End access](#turn-off-controls) whenever you wish.

### Do I need a network switch?

Alzeo can use a trusted LAN, a tailnet or a direct link. For eight machines,
pair the controller with each of the other seven. Each pair needs connectivity
in both directions. Pairing only the neighbors in a ring will leave more
distant machines out of the controller's list.

The high-speed QSFP network can be separate from the network you use to
pair the machines. The [NVIDIA Sync Cluster Assistant](https://docs.nvidia.com/sync/latest/cluster-assistant.html)
can configure three or four Sparks in a ring. For five to eight it requires
a switch. [NVIDIA recommends a switch for eight](https://developer.nvidia.com/blog/running-frontier-class-ai-models-across-8-nvidia-dgx-spark-nodes).
[OpenZeka also tested a manually configured ring of eight](https://whitepapers.openzeka.com/papers/dgx-spark-8node-switchless-ring-tensor-parallel/).
Each machine in that ring has direct links to two neighbors.

For example, keep your QSFP ring and use a trusted LAN or tailnet for Alzeo.
Pair all seven peers by their addresses on that network. Check that the
controller and each peer can reach each other on TCP port 30002. Alzeo
also routes model requests over the paired connections. This tab does
not configure the QSFP interfaces or split a model across machines.

<a id="3-try-a-change"></a>

## Review and apply changes

1. Start with idle machines and non-sensitive traffic. For a test record, choose
   **Start new timeline** before the switch and keep this tab visible.
2. Select one installed text model on each card you want to change. Choose
   **Review changes**, check each Spark, model and request count, then apply.
   Each Spark checks its own resources and works independently. A failure on one
   leaves the other results in place.
3. Watch for **Ready** and check **Now** on each Spark. **Previous change finished**
   means the last job completed but the active model no longer matches. For **Unknown**
   or **No model list**, check the peer locally.
4. Send a short prompt to each model through the controller's proxy (default port 30001).
   Use distinct IDs and check **Traffic** on the intended machines. You can get the IDs
   from `GET /v1/models` on the controller when its local engine is ready. If only peers
   are running, the controller returns HTTP 503 for this list. Get each ID on its own
   Spark instead. The controller can still forward a request naming a peer's model.
   If no visible machine serves a name, the [local fallback](pair.md#what-a-client-sees)
   can answer with a different model.

By default, the switch waits up to 30 minutes for the engine and proxy to report zero
requests. The counts can overlap. During checking or waiting, the initiating cockpit
or the receiving Spark's owner can choose **Cancel change**. To test it, send a harmless
request, apply a switch with interruption unchecked and cancel while it waits.

Only test interruption with disposable traffic. When both counts agree and are positive,
you can explicitly interrupt that many requests on that Spark. Review again if a count
changes. Counts cannot identify the requests. The local proxy temporarily refuses
new text requests while the old model stops, even if the stop takes more than
30 seconds. If the stop command fails or times out, Alzeo won't start the next
model. The proxy keeps refusing new text requests until the stop finishes or
systemd confirms a stable service with no pending job. If Alzeo can't read
that state, check the service on the affected Spark. Clients that connect
directly to an engine bypass this protection.

Keep the cockpit services running. After waiting, a remote switch needs fresh contact
with the controller before stopping the old model. Clients can see errors during a
switch. If a switch fails after the previous model stops, recover in **Lanes** on
that Spark.

**Waiting for confirmation** means the change may already be running. Alzeo never
resends it automatically. Check the job and active model on that Spark before choosing
**I checked this Spark**. Reloading clears the reminder and the timeline.

<a id="4-share-a-result-if-you-wish"></a>

## Share a trial report

In [discussion #45](https://github.com/hasso5703/alzeo/discussions/45), please share
the Alzeo version, number of physical Sparks, link type, what you tried, the expected
result and what happened. Leave private details out of public comments.

A report is optional. Choose **Preview trial report**, review it, then **Download JSON**
or **Copy trial report**. For link or model-list problems, use **Check setup** and
**Download TXT**. Preview again if readings change. Nothing uploads automatically.
Both reports omit prompts, model names, addresses, machine names, keys and raw logs.

The timeline records only what this tab sees. It numbers machines, lanes and attempts
and keeps the last 512 events, including versions, relative times, counts and job states.
It flags missed history or a stopped recording. The interruption count is the number
authorized at dispatch. A ready match means the observed job and active lane agree.

## Turn off controls

- On the receiving Spark, choose **Revoke control** to block further changes from
  that controller. A stop or start already accepted may still finish. Check **Now**
  and **Lanes** if a change was in progress.
- On the controller, choose **Release control** for each peer. If unconfirmed, use
  **Retry release** or revoke access on the receiving Spark.
- Choose **Turn off controls** in each enabled cockpit to return to read-only mode.
  **Pairing and shared routing remain in place.** To remove a pair as well, run
  `python3 ~/dgx-spark-qwen38/clients/pair.py remove spark2` on the controller,
  replacing `spark2` with that peer's name. [Check both ends](pair.md#pair-the-boxes)
  with `pair.py status`.

<a id="5-return-to-your-original-version"></a>

## Return from a detached checkout

Only early volunteers who checked out a detached commit need this step. Save your
report, let requests and jobs finish and [turn off controls](#turn-off-controls).
On each affected Spark, use the original clone and set `branch` to the local branch
you recorded before the trial (`stable` or `main`). If you didn't write it down,
run `git reflog -10` in the clone. Look for the entry that moved from your branch
to the trial commit. If you cannot identify that branch, stop here.
Back up local edits and custom files before switching.

```bash
(
  set -e
  cd ~/dgx-spark-qwen38
  branch=stable
  git status --short --branch
  current=$(git branch --show-current)
  changes=$(git status --porcelain --untracked-files=no)
  test -z "$current" || { echo "Already on a branch. Check it first." >&2; exit 1; }
  test -z "$changes" || { echo "Save your local changes first." >&2; exit 1; }
  git show-ref --verify "refs/heads/$branch"
  git branch saved-multi-spark HEAD
  git switch --no-overwrite-ignore "$branch"
  git status --short --branch
)
```

This keeps the detached commit and its history on `saved-multi-spark`. If that name
already exists, choose an unused backup name. Unrelated untracked files can stay.
If Git reports that a file would be overwritten, move your copy outside the checkout
and check the branch before retrying. Avoid a forced update. Verify the branch and
the commit printed by `git show-ref` against your notes, then run the
[ordinary update](#install-or-update-alzeo) and check **Now** on each Spark.
