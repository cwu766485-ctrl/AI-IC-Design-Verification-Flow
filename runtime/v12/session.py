"""V1.2 offline evidence session on a caller-provided, frozen candidate pool."""
from runtime.evidence.evidence_packet import rtl_candidates
from runtime.hardware_debug import HardwareDebug
from runtime.v12.static_localization import localize


class V12Debug(HardwareDebug):
    def set_pool(self, pool, mode):
        self.ranking, self.static_audit = localize(self, pool, mode=mode)
        shared = [item for item in self.candidates if item["kind"] != "RTL"]
        self.candidates = shared + rtl_candidates(self.store, self.ranking[:200])
        self.init_delivery_state()
        return self.ranking

    def directed_static_query(self, budget=12000):
        """One independent, budgeted diagnostic page of supported controls."""
        if not 1024 <= budget <= 12000:
            raise ValueError("invalid diagnostic budget")
        rows = [r for r in self.ranking if r.get("ranking_features", {}).get("static_priority")]
        self.init_delivery_state()
        return self.batch([{"action": "expand", "method": "get_ranked_suspects", "args": {"offset": 0, "limit": min(len(rows), 100)}}], budget) if rows else {"items": [], "status": "UNBOUND"}
