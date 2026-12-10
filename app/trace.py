"""Run trace: every LLM call, tool call, check and decision is written as a Step, as it happens.

Steps are committed one by one in their own session, so a run that crashes half-way still leaves
the trace of everything up to the crash.
"""
import time
from contextlib import contextmanager

from .db import SessionLocal, Step
from .llm import LLM, LLMResult


def _jsonable(v):
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    if isinstance(v, (str, int, float, bool)) or v is None:
        return v
    if hasattr(v, "isoformat"):
        return v.isoformat()
    return str(v)


class StepHandle:
    def __init__(self):
        self.output: dict = {}
        self.ok = True
        self.tokens_in = 0
        self.tokens_out = 0


class Tracer:
    def __init__(self, run_id: int | None):
        self.run_id = run_id
        self.seq = 0
        self.tokens_in = 0
        self.tokens_out = 0

    @contextmanager
    def step(self, agent: str, kind: str, name: str, input: dict | None = None):
        h = StepHandle()
        t = time.perf_counter()
        try:
            yield h
        except Exception as e:
            h.ok = False
            h.output = {**h.output, "error": f"{type(e).__name__}: {e}"}
            raise
        finally:
            self._write(agent, kind, name, input or {}, h, int((time.perf_counter() - t) * 1000))

    def record(self, agent: str, kind: str, name: str, input: dict | None = None, output: dict | None = None,
               ok: bool = True):
        h = StepHandle()
        h.output, h.ok = output or {}, ok
        self._write(agent, kind, name, input or {}, h, 0)

    def _write(self, agent, kind, name, input, h: StepHandle, ms: int):
        self.seq += 1
        self.tokens_in += h.tokens_in
        self.tokens_out += h.tokens_out
        if self.run_id is None:
            return
        with SessionLocal() as s:
            s.add(Step(run_id=self.run_id, seq=self.seq, agent=agent, kind=kind, name=name,
                       input=_jsonable(input), output=_jsonable(h.output), ok=h.ok, duration_ms=ms,
                       tokens_in=h.tokens_in, tokens_out=h.tokens_out))
            s.commit()

    def llm(self, agent: str, llm: LLM, name: str, system: str, user: str) -> LLMResult:
        """Call the model and trace it (prompt, raw answer, tokens, time)."""
        with self.step(agent, "llm", name, {"model": llm.model, "system": system, "user": user}) as h:
            res = llm.json(system, user)
            h.output = {"json": res.data}
            h.tokens_in, h.tokens_out = res.tokens_in, res.tokens_out
        return res


class NullTracer(Tracer):
    """For tool calls made outside a run (e.g. from Claude Desktop over MCP)."""

    def __init__(self):
        super().__init__(None)
