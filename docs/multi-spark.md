# Multi-Spark beta trial

Run **Qwen on one Spark and Mistral 5 Nano on another**. Choose both from one browser.
You can select a different installed text model on each of two, four or eight machines.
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
  test -z "$(git status --porcelain)" || { echo "Keep your local changes safe first." >&2; exit 1; }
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

1. Choose one Spark as the controller. Check that each box has a distinct name.
   Set up [SSH and the pair connection](pair.md#before-you-start) between this Spark and
   each of the others. Both directions must work. You can use an existing LAN or tailnet.
   See the [link guide](pair.md#multi-spark-beta) for ConnectX-7.
2. On the controller, open **Multi-Spark**. For a new pair, enter the other Spark's IPv4
   address in the pairing helper and copy the command into a terminal on the controller.
   The [pairing guide](pair.md#pair-the-boxes) also covers different SSH users and return
   addresses. Pairing enables shared model routing. Existing pairs appear automatically.
3. Check both cards. On a working pair, the machines can serve models through a shared
   endpoint even when controls are off. Repeat for the other six peers in an eight-Spark
   setup. A direct pair means a relationship in Alzeo, regardless of the cables or switch.
   The controller reads the first eight direct peers. It never follows a peer's other pairs.
4. Choose **Enable controls** in each cockpit. On the controller choose **Request control**
   on the other Spark's card. Open **Multi-Spark** there and compare the eight characters.
   If they match and you trust everyone with access to the controller, choose **Allow control**.
   Approve each machine separately. Use **Decline** for an unexpected request.

An offer lasts five minutes. Approval lasts up to four hours, in one direction, and covers
all signed-in operators of the controlling cockpit. Restarting either cockpit requires
a new approval. Choose **Revoke control** on the receiving Spark or **Release control** on
the controller to end access. Turning off controls does not remove a pair.

## 3. Try a change

- Start with two idle Sparks. Use **Lanes** on each box to install or repair a missing
  model first. Select one model per card and choose **Review changes**. Check the names
  and models. Apply the changes and watch each card until it reports **Ready**.
  Check **Now** on each box and try a short prompt on each model.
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
leave a switch unfinished. If the previous model already stopped, open **Lanes** on
that Spark to recover. A lost reply is not a refusal. Check the current model and
job before sending another change. There is no automatic command replay.

## 4. Share a result if you wish

Use **Start new timeline** before the trial. Keep the tab visible for the most complete
record, since it records only the states it sees. After the machines settle, choose
**Preview trial report**, read it, then **Download JSON** or **Copy report**. For link
and model-list problems, use **Check setup** and **Download TXT**. Preview again if
a new reading arrives. There is no automatic upload.

The timeline assigns numbers to machines, lanes and attempts. It includes versions,
relative times, counts and job states. A ready match means the latest observed job state
and active lane agree. A later model change can make that match inconclusive. The
interruption count is the number authorized at dispatch. The report retains the last
512 changes and flags dropped readings or a stopped recording. Reloading clears it.
Neither report includes prompts, model names, addresses, machine names, keys or raw logs.

In [discussion #45](https://github.com/hasso5703/alzeo/discussions/45), please share
the build commit, number of Sparks, type of link, what you tried, the expected result
and what you saw. A reviewed report is optional. Please keep private details out of
public comments.

## 5. Return to your original version

End the trial in **Multi-Spark**. If you also want to undo shared routing, remove only
the new pairs you added. Check both ends with `pair.py status`. Wait for jobs and
client requests to finish. On each machine, use the original branch you noted above.
For an installation that started on `main`, replace `stable` with `main`.

```bash
cd ~/dgx-spark-qwen38 &&
test -z "$(git status --porcelain)" &&
git switch --no-overwrite-ignore stable &&
git rev-parse HEAD &&
./install.sh
```

Verify the original branch and commit, reload the cockpit and check **Now** and
**Lanes**. Confirm that your intended model serves a short request. Use the normal
Alzeo update path again from that branch.
