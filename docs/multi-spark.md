# Multi-Spark beta trial

Run **Qwen on one Spark and Mistral 5 Nano on another**. Choose both from one browser.
You can select a different installed text model on each of two to eight machines.
Each model runs on its own GPU. Splitting one model across GPUs is a separate project.

This is an opt-in trial for people with two or more machines. We tested the interface and
switches with simulated machines and checked the paired proxies on one host. We still need
volunteers to check physical links, GPU starts and recovery across separate Sparks.

## 1. Install the same build on each Spark

Start with working Alzeo installations, the cockpit enabled and your chosen models already
prepared. Plan for downtime. Stop client traffic first, including traffic from other Sparks.
The installer can restart services, including the proxy. Back up your settings and any
custom units before switching. Test with non-sensitive workloads.

On **each** Spark, use the normal Alzeo account. This example assumes the default clone.
If you have local changes, a custom branch, a pending update or a different installation
path, review your setup first. Keep a note of your original branch and commit.

```bash
cd ~/dgx-spark-qwen38 &&
git status --short --branch &&
git rev-parse HEAD
```

With a clean checkout on `stable` or `main`, run the following block. It leaves the original
branch in place. Compare the commit shown on all machines before enabling controls.

```bash
(
  set -e
  cd ~/dgx-spark-qwen38
  case "$(git branch --show-current)" in
    stable|main) ;;
    *) echo "Start on stable or main." >&2; exit 1 ;;
  esac
  changes=$(git status --porcelain)
  test -z "$changes" || { echo "Keep your local changes safe first." >&2; exit 1; }
  git fetch https://github.com/hasso5703/alzeo.git refs/heads/beta/multi-spark
  build=$(git rev-parse --verify 'FETCH_HEAD^{commit}')
  git switch --no-overwrite-ignore --detach "$build"
  git rev-parse HEAD
  ./install.sh
)
```

You will see a detached checkout during the trial. Use the rollback below before returning
to automatic updates or switching channels. The release number alone does not distinguish
a trial build. Keep the Git commit for your feedback. If installation fails, stop there
and use the rollback on that machine.

## 2. Connect one machine at a time

1. Choose one Spark as the controller. Each box needs a distinct name. Check it with
   `python3 ~/dgx-spark-qwen38/clients/pair.py identity`. If needed, **before pairing**,
   set a unique name on each new box with `python3 ~/dgx-spark-qwen38/clients/pair.py name spark1`,
   using `spark2`, `spark3` and so on for the others. Leave existing pairs intact.
   Set up [SSH](pair.md#before-you-start) from the controller to each peer. The two
   proxies need TCP port 30002 in **both** directions over a trusted network, such as
   a LAN or tailnet. See the [link guide](pair.md#multi-spark-beta) for ConnectX-7.
2. On the controller, open **Multi-Spark**. For a new pair, enter the other Spark's IPv4
   address in the pairing helper and copy the command into a terminal on the controller.
   The [pairing guide](pair.md#pair-the-boxes) also covers different SSH users and return
   addresses. Pairing enables shared model routing. Existing pairs appear automatically.
3. Check both cards. On a working pair, the machines can serve models through a shared
   endpoint even when controls are off. Repeat for the other six peers in an eight-Spark
   setup. A direct pair means a relationship in Alzeo, regardless of the cables or switch.
   Check the controller with `python3 ~/dgx-spark-qwen38/clients/pair.py status`.
   For eight machines, you should see seven direct peers. The controller reads up to
   eight direct peers. It never follows a peer's other pairs.
4. Choose **Enable controls** in each cockpit. On the controller choose **Request control**
   on the other Spark's card. Open **Multi-Spark** there and compare the eight characters.
   If they match and you trust everyone with access to the controller, choose **Allow control**.
   Approve each machine separately. Use **Decline** for an unexpected request.

An offer lasts five minutes. If a peer is unavailable, check that it runs this build
with controls enabled. Use **Retry request** or **Withdraw request** on the controller.
Approval lasts up to four hours or 256 changes, in one direction, for all signed-in
operators of the controlling cockpit. Restarting either cockpit requires a new approval.
Choose **Revoke control** on the receiving Spark or **Release control** on the controller
to end access. Turning off controls leaves shared model routing in place.

## 3. Try a change

- Choose **Start new timeline** on the controller. Keep this tab open throughout the trial.
- Start with two idle Sparks. Use **Lanes** on each box to install or repair a missing
  model first. Select one model per card and choose **Review changes**. Check the names
  and models. Apply the changes and watch each card until it reports **Ready**.
  Check **Now** on each box. **Previous change finished** means the last job completed
  but the active model no longer matches. If you see **Unknown** or **No model list**,
  check the peer locally before drawing conclusions.
- Send a short prompt to each model through **port 30001 on the controller**. Use
  distinct model IDs from its model list and check **Traffic** on the intended machines.
  A peer can route only to its own direct pairs. If no visible machine serves a name,
  the [local fallback](pair.md#what-a-client-sees) can answer with a different model.
- Repeat on four or eight machines if available. Each Spark can finish independently.
  A failure on one leaves the results on the others in place.
- To test waiting, send a harmless request through Alzeo on one Spark. Review a change
  there and leave interruption unchecked. The switch waits for both the engine and the
  proxy to report zero for up to 30 minutes. The two counts can include the same
  request. Do not add them together.
- Try **Cancel change** while a switch is waiting. The running model should stay up.
  Cancellation ends when stopping or starting begins. Only the initiating cockpit or
  the owner of the receiving Spark can cancel a waiting change.
- Optional, with disposable traffic only. If the engine and proxy agree on a positive
  request count, you can explicitly interrupt that number. If either count changes,
  review again. The number cannot establish the identities of the requests. Keep
  clients on the Alzeo proxy. Clients talking directly to the engine can bypass its
  short reservation during a stop.

Leave both cockpit services running. The controller follows an accepted change even
if your phone locks. After a wait, the worker requires fresh contact before stopping.
A loss of contact, revoked access, changed configuration or insufficient memory can
leave a switch unfinished. Clients can see errors during a switch. If the previous
model already stopped, open **Lanes** on that Spark to recover.

**Waiting for confirmation** means the change may already be running. Alzeo will
not send it again automatically. Keep the tab open. Check the job and the active
model on the receiving Spark. Only then choose **I checked this Spark** if the
message remains. Reloading the page clears that reminder and the trial history.

## 4. Share a result if you wish

Keep the tab visible for the most complete record. It records only the states it sees. After the machines settle, choose
**Preview trial report**, read it, then **Download JSON** or **Copy trial report**. For link
and model-list problems, use **Check setup** and **Download TXT**. Preview again if
a new reading arrives. There is no automatic upload.

The timeline assigns numbers to machines, lanes and attempts. It includes versions,
relative times, counts and job states. On its first reading of each Spark, the timeline
counts a change still in progress and skips one that already finished. Until a paired
Spark replies, its live state is unknown. A ready match means the latest observed job
state and active lane agree. A later model change can make that match inconclusive. The
interruption count is the number authorized at dispatch. The report retains the last
512 changes and flags dropped readings or a stopped recording. Reloading clears it.
Neither report includes prompts, model names, addresses, machine names, keys or raw logs.

In [discussion #45](https://github.com/hasso5703/alzeo/discussions/45), please share
the build commit, number of Sparks, type of link, what you tried, the expected result
and what you saw. A reviewed report is optional. Please keep private details out of
public comments.

## 5. Return to your original version

Stop new client traffic on all boxes and wait for jobs and requests to finish.
Save your report first. On the controller choose **Release control** for each peer.
If the release is unconfirmed, choose **Retry release** on the controller
or **Revoke control** on the receiving Spark.
Choose **Turn off controls** on each enabled cockpit. To undo shared routing too,
use `python3 ~/dgx-spark-qwen38/clients/pair.py remove spark2` on the **controller**
for each new pair, replacing `spark2` with that peer's name. Check both ends with
`pair.py status` before leaving the beta.

On each machine, set `branch` to the original branch (`stable` or `main`) and replace
`PASTE_ORIGINAL_COMMIT` with the full commit recorded in step 1 on that machine.
The block stops if the branch moved or there are local changes.

```bash
(
  set -e
  cd ~/dgx-spark-qwen38
  branch=stable
  original=PASTE_ORIGINAL_COMMIT
  case "$branch" in
    stable|main) ;;
    *) echo "Check your original branch." >&2; exit 1 ;;
  esac
  changes=$(git status --porcelain)
  test -z "$changes" || { echo "Keep your local changes safe first." >&2; exit 1; }
  before=$(git rev-parse --verify "refs/heads/$branch^{commit}")
  test "$before" = "$original" || { echo "Check the original commit and branch." >&2; exit 1; }
  git switch --no-overwrite-ignore "$branch"
  test "$(git rev-parse HEAD)" = "$original"
  ./install.sh
)
```

Verify the original branch and commit, reload the cockpit and check **Now** and
**Lanes**. Confirm that your intended model serves a short request. Use the normal
Alzeo update path again from that branch.
