"""Read-only historical replay with a session-scoped index over verified replies."""
import argparse
from collections import defaultdict
from pathlib import Path
import json

from tools.final_trial.client import _blocks, focus_plan
from tools import final_trial_replay


class SessionEvidenceIndex:
    """Index only complete, previously verified replies from one session/version."""
    def __init__(self, session_id, source_version):
        self.session_id = session_id
        self.source_version = source_version
        self._replies = []
        self._paths = defaultdict(set)
        self._aliases = {}
        self._conflict = False

    def register(self, reply, *, session_id, source_version):
        if session_id != self.session_id or source_version != self.source_version:
            raise ValueError("citation session or source version changed")
        index = len(self._replies)
        self._replies.append(reply)
        for alias, _, path, lo, hi, excerpt in _blocks(reply):
            entry = (path,lo,hi,tuple(excerpt))
            if self._aliases.setdefault(alias,entry) != entry:
                self._conflict = True
            self._paths[path].add(index)

    def plan(self, ranges, limit, *, full_read=False):
        if full_read or self._conflict:
            return ranges,"",limit
        relevant = sorted({i for row in ranges for i in self._paths.get(row["path"],())})
        return focus_plan(ranges, (self._replies[i] for i in relevant), limit)


def replay_indexed(history):
    original = final_trial_replay.focus_plan
    index = None
    current = None
    consumed = 0
    generation = 0
    def planner(ranges, prior, cap):
        nonlocal index,current,consumed,generation
        # `incremental` allocates a separate list for each independent session.
        if prior is not current:
            current=prior
            generation+=1
            index=SessionEvidenceIndex(generation,"sealed-historical-public-packet")
            consumed=0
        for reply in prior[consumed:]:
            index.register(reply,session_id=generation,source_version="sealed-historical-public-packet")
        consumed=len(prior)
        return index.plan(ranges,cap)
    final_trial_replay.focus_plan=planner
    try:
        return final_trial_replay.experiment(history)
    finally:
        final_trial_replay.focus_plan=original


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--history",type=Path,required=True)
    p.add_argument("--old",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    args=p.parse_args()
    baseline=json.loads(args.old.read_text())
    indexed=replay_indexed(args.history)
    expected={"C":(974,63340,40407,21,14),"D":(662,43049,30178,11,8)}
    result={"arms":{},"sessions":0,"provider_results":"NOT_RUN","simulations":0}
    for arm, (lines,plain,reused,plain_calls,reused_calls) in expected.items():
        a=baseline["arms"][arm]["equal_coverage"]
        b=indexed["arms"][arm]["equal_coverage"]
        if (a["plain"]["requested_lines"],a["plain"]["printed_bytes"],a["incremental"]["printed_bytes"],a["plain"]["gateway_calls"],a["incremental"]["gateway_calls"]) != (lines,plain,reused,plain_calls,reused_calls):
            raise ValueError("historical baseline metrics mismatch")
        if any(a[m]["requested_lines"]!=lines or b[m]["requested_lines"]!=lines for m in ("plain","incremental")):
            raise ValueError("coverage mismatch")
        result["arms"][arm]={"plain":a["plain"],"v11_reuse":a["incremental"],"v12_index":b["incremental"],"historical_query_seal":indexed["arms"][arm]["history_sha256"]}
    old_bytes=sum(a["v11_reuse"]["printed_bytes"] for a in result["arms"].values())
    new_bytes=sum(a["v12_index"]["printed_bytes"] for a in result["arms"].values())
    old_calls=sum(a["v11_reuse"]["gateway_calls"] for a in result["arms"].values())
    new_calls=sum(a["v12_index"]["gateway_calls"] for a in result["arms"].values())
    result.update(engineering_pass=all(a["v12_index"]["printed_bytes"]<=a["v11_reuse"]["printed_bytes"] and a["v12_index"]["gateway_calls"]<=a["v11_reuse"]["gateway_calls"] for a in result["arms"].values()),
                  incremental_gain=10*new_bytes<=9*old_bytes or 10*new_calls<=9*old_calls,
                  combined={"v11_bytes":old_bytes,"v12_bytes":new_bytes,"v11_calls":old_calls,"v12_calls":new_calls})
    result["selected_common_client"]="V12_INDEX" if result["engineering_pass"] and result["incremental_gain"] else "V11_REUSE"
    with args.output.open("x") as stream: json.dump(result,stream,indent=2)
    print(json.dumps({k:result[k] for k in ("engineering_pass","incremental_gain","combined","selected_common_client")},indent=2))


if __name__=="__main__": main()
