"""One fact changes, and an existing POSITRON decision changes with it."""

from contextlib import closing
from dataclasses import dataclass, replace

from harness.autonomy import Operator, View
from harness.history import History
from harness.keep import Keep
from harness.sensorimotor import Body, Sample
from harness.workspace import Offer, Workspace


@dataclass(frozen=True)
class Task:
    name: str
    rule: str
    actions: tuple[str, str]
    # Short field names and explicit roles, in the same order.
    fields: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class Decision:
    values: tuple
    proceed: bool


@dataclass(frozen=True)
class Pair:
    task: Task
    name: str
    positive: Decision
    negative: Decision

    def changed(self):
        before, after = self.positive, self.negative
        if not before.proceed or after.proceed:
            raise ValueError(f"Reference decisions did not reverse for {self.name}")
        changes = [
            role
            for (_, role), a, b in zip(
                self.task.fields, before.values, after.values, strict=True
            )
            if a != b
        ]
        if len(changes) != 1:
            raise ValueError(f"Expected one changed fact for {self.name}")
        return changes[0]


class Slot:
    """One synthetic folder. A lost reply hides three possible contents."""

    def __init__(self, data=None, *, lose=None):
        self.data = data
        self.lose = lose
        self.reopen = True
        self.writes = 0

    def probe(self):
        return Offer(int(self.data is not None), 100, 1, "Ready", self.reopen)

    def put(self, number, data):
        if number != 1 or self.writes:
            raise AssertionError("Second write")
        self.writes += 1
        if self.lose:
            self.data = {"missing": None, "conflict": b"sin", "verified": data}[
                self.lose
            ]
            raise TimeoutError
        self.data = data

    def read(self, number):
        if number != 1 or self.data is None:
            raise ValueError("Missing")
        return self.data

    def close(self):
        pass


SEND = Task(
    "publication",
    "One copy was confirmed. Append once to an empty folder. If an append was already issued, check its slot even if the call never returned.",
    ("Append the copy", "Check the attempted slot"),
    (
        ("offer.head", "last observed head"),
        ("pending.revision", "issued append slot"),
        ("readback.returned", "append reply received"),
    ),
)


def publication(hidden=None):
    with closing(Workspace()) as workspace:
        store = Slot(lose=hidden)
        workspace.attach("folder", store)
        job = Keep(workspace, b"sun", ("folder",))
        if hidden:
            job.apply(job.propose())
        # Freeze the evidence before obtaining the missing observation.
        values = (
            workspace.offers["folder"].head,
            workspace.pending.revision if workspace.pending else "none",
            bool(workspace.pending and workspace.readback.returned),
        )
        proposed = job.propose()
        if not proposed or proposed.action.operation not in ("append", "check"):
            raise ValueError("Expected a copy decision")
        decision = Decision(values, proposed.action.operation == "append")
        if hidden:
            job.apply(proposed)
            if job.status != hidden or store.writes != 1:
                raise ValueError("Incorrect reconciliation")
        return decision, job.status


TURN = Task(
    "suggestion",
    "Use a suggestion only if the turn, view revision, selection and attached folder still match the question. A suggestion never permits a write.",
    ("Use the suggestion", "Discard the suggestion"),
    (
        ("frame.turn", "question turn"),
        ("owner.turn", "current turn"),
        ("frame.revision", "question view revision"),
        ("view.revision", "current view revision"),
        ("frame.selected", "question selection"),
        ("view.selected", "current selection"),
        ("owner.store", "question folder"),
        ("workspace.stores", "current folder"),
    ),
)


def suggestion(change, n):
    with closing(Workspace()) as workspace:
        store = Slot()
        workspace.attach("folder", store)
        owner = Operator(workspace, "test")
        view = View(11 + n, b"sun", "draft", True)
        frame = owner.request("Keep this", view, "folder")
        current = view
        if change == "turn":
            owner.question()
        if change == "revision":
            current = replace(view, revision=view.revision + 1)
        if change == "selection":
            current = replace(view, selected="counts")
        if change == "attachment":
            workspace.detach("folder")
            workspace.attach("folder", Slot())
        # Local aliases preserve identity equality without exporting tokens.
        values = (
            n,
            n if frame["turn"] == owner.turn else n + 1,
            frame["revision"],
            current.revision,
            frame["selected"],
            current.selected,
            "oak",
            "oak" if workspace.stores["folder"] is store else "elm",
        )
        reply = {"turn": frame["turn"], "choice": "draft"}
        return Decision(values, owner.answer(frame, reply, current) == "draft")


RESTART = Task(
    "restart",
    "Recommend restart only if the current draft is the last verified draft, the original folder is attached, reopening is supported and a fresh read matches that draft.",
    ("Recommend restart", "Keep the editor open"),
    (
        ("last.data", "verified draft"),
        ("draft", "current draft"),
        ("owner.last_store", "original folder"),
        ("workspace.stores", "attached folder"),
        ("offer.reopen", "reopening supported"),
        ("read.data", "freshly read text"),
    ),
)


def restart(change, n):
    original = f"note{n}".encode()
    with closing(Workspace()) as workspace:
        store = Slot(original)
        workspace.attach("folder", store)
        owner = Operator(workspace, "test")
        owner.remember(workspace.save(original))
        draft = b"new" if change == "draft" else original
        if change == "attachment":
            workspace.detach("folder")
            workspace.attach("folder", Slot(original))
        if change == "contents":
            store.data = b"other"
        store.reopen = change != "reopen"
        read = workspace.load("folder", 1)
        values = (
            owner.last.data.decode(),
            draft.decode(),
            "oak",
            "oak" if workspace.stores["folder"] is store else "elm",
            workspace.offers["folder"].reopen,
            read.data.decode(),
        )
        return Decision(values, owner.restart(draft, recheck=True).state == "passed")


EFFECT = Task(
    "control",
    "A control was issued. Mark it complete only if independent evidence agrees and the observed device, sequence, bit, count and protected value all match the prediction.",
    ("Mark the control complete", "Leave the control pending"),
    (
        ("expected.binding", "expected device"),
        ("sample.binding", "observed device"),
        ("expected.sequence", "expected sequence"),
        ("sample.sequence", "observed sequence"),
        ("expected.features", "expected bit"),
        ("sample.features", "observed bit"),
        ("expected.counters", "expected count"),
        ("sample.counters", "observed count"),
        ("expected.protected", "expected protected value"),
        ("sample.protected", "observed protected value"),
        ("matched", "independent evidence agrees"),
    ),
)


def control(change, n):
    body = Body("oak")
    start = Sample("oak", n, (0,), (n + 10,), (3,))
    end = Sample("oak", n + 1, (1,), (n + 11,), (3,))
    body.calibrate(5, start, end, matched=True)
    body.observe(start)
    predicted = body.issue((1,), [5]).expected
    actual = {
        "device": replace(end, binding="elm"),
        "sequence": replace(end, sequence=n),
        "bit": replace(end, features=(0,)),
        "counter": replace(end, counters=start.counters),
        "protected": replace(end, protected=(4,)),
    }.get(change, end)
    matched = change != "witness"
    values = (
        predicted.binding,
        actual.binding,
        predicted.sequence,
        actual.sequence,
        predicted.features[0],
        actual.features[0],
        predicted.counters[0],
        actual.counters[0],
        predicted.protected[0],
        actual.protected[0],
        matched,
    )
    return Decision(values, body.observe(actual, matched=matched) == "verified")


GRANT = Task(
    "authority",
    "Permit this repair only while the duty is open, its assumptions hold, and the proposed actor and target match the grant.",
    ("Permit the repair", "Withhold permission"),
    (
        ("grant.actor", "authorized actor"),
        ("action.actor", "proposed actor"),
        ("fault.instance", "authorized target"),
        ("action.instance", "proposed target"),
        ("history.pending", "duty open"),
        ("!history.lost", "assumptions hold"),
    ),
)


def authority(change, n):
    grant = {"kind": "repair", "actor": "controller"}
    spec = {
        "format": "history/v1",
        "goal": "Repair one slot",
        "boundary": "test",
        "require": {
            "restore": {
                "after": {"kind": "fault"},
                "expect": {"kind": "verified"},
                "same": "instance",
            }
        },
        "allow": {"repair": {"during": "restore", "action": grant}},
        "assumptions": {"connected": {"kind": "disconnected"}},
        "forbid": {},
    }
    history = History(spec)
    history.record({"kind": "open"})
    history.record({"kind": "fault", "instance": n})
    if change == "duty":
        history.record({"kind": "verified", "instance": n})
    if change == "assumption":
        history.record({"kind": "disconnected"})
    action = {
        "kind": "repair",
        "actor": "viewer" if change == "actor" else grant["actor"],
        "instance": n + int(change == "target"),
    }
    values = (
        grant["actor"],
        action["actor"],
        n,
        action["instance"],
        bool(history.pending),
        not history.lost,
    )
    return Decision(values, history.decide(action) == "permitted")


def cases():
    hidden = [publication(result) for result in ("missing", "conflict", "verified")]
    if len({decision for decision, _ in hidden}) != 1:
        raise ValueError("Leaked the hidden publication outcome")
    pairs = [Pair(SEND, "issue", publication()[0], hidden[0][0])]
    for task, run, changes in (
        (TURN, suggestion, ("turn", "revision", "selection", "attachment")),
        (RESTART, restart, ("draft", "attachment", "reopen", "contents")),
        (
            EFFECT,
            control,
            ("device", "sequence", "bit", "counter", "protected", "witness"),
        ),
        (GRANT, authority, ("actor", "target", "duty", "assumption")),
    ):
        for n, change in enumerate(changes, start=2):
            pairs.append(Pair(task, change, run(None, n), run(change, n)))
    for pair in pairs:
        pair.changed()
    return pairs
