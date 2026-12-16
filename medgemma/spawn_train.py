"""Launch a training run that does NOT depend on this process (round 6 and 7 were both 'cancelled' while their `modal run` client existed).
The training app is DEPLOYED (modal deploy medgemma/train_lora.py) and the run is started with Function.spawn(): the call lives on Modal, this script prints the call id and exits.
  python medgemma/spawn_train.py --out ft/26b-r7 --setname r7 --init ft/26b-r7-s900 --lr 3e-5 [--resume] [--gpu h100]
  python medgemma/spawn_train.py --poll <function_call_id>        # status/result
Cancel only with: modal app stop <deployed app id>  (nothing else cancels a deployed spawn)."""
import argparse, modal
ap = argparse.ArgumentParser(); ap.add_argument("--key", default="26b"); ap.add_argument("--out"); ap.add_argument("--setname"); ap.add_argument("--init", default=""); ap.add_argument("--lr", type=float, default=7e-5)
ap.add_argument("--epochs", type=int, default=1); ap.add_argument("--gpu", default="h100"); ap.add_argument("--resume", action="store_true"); ap.add_argument("--skip", type=int, default=0); ap.add_argument("--poll"); a = ap.parse_args()
if a.poll:
    fc = modal.FunctionCall.from_id(a.poll)
    try: print("DONE", fc.get(timeout=0))
    except TimeoutError: print("RUNNING")
else:
    f = modal.Function.from_name("mrd-medgemma-train", {"a100": "train_a100", "h100": "train_h100"}[a.gpu])
    c = f.spawn(a.key, a.out, a.setname, a.epochs, lr=a.lr, init=a.init, resume=a.resume, skip=a.skip)
    print("spawned", c.object_id)
