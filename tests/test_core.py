import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gpuprices import http  # noqa: E402
from gpuprices.models import LIVE, ON_DEMAND, normalize_gpu  # noqa: E402
from gpuprices.sources import aggregate_offers, html_to_text, prices_after  # noqa: E402
from gpuprices.store import Store  # noqa: E402


class NormalizeTest(unittest.TestCase):
    def test_names(self):
        cases = {
            "NVIDIA H100 80GB HBM3": "H100 SXM",
            "H100_SXM": "H100 SXM",
            "H100 PCIe": "H100 PCIe",
            "NVIDIA GB200 NVL72": "GB200",
            "NVIDIA HGX B200": "B200",
            "A100_SXM4": "A100 80GB",
            "A100 40GB": "A100 40GB",
            "L40S": "L40S",
            "NVIDIA L40": "L40",
            "RTX_4090": "RTX 4090",
            "AMD Instinct MI300X": "MI300X",
            "Nvidia H200 141GB GPU running in Americas": "H200",
        }
        for raw, want in cases.items():
            self.assertEqual(normalize_gpu(raw), want, raw)
        self.assertIsNone(normalize_gpu("Intel Xeon"))


class AggregateTest(unittest.TestCase):
    def test_median_low_count(self):
        q = aggregate_offers("vast", LIVE, [
            ("H100_SXM", ON_DEMAND, 2.0, None),
            ("H100 SXM", ON_DEMAND, 3.0, None),
            ("H100_SXM", ON_DEMAND, 4.0, None),
            ("junk", ON_DEMAND, 1.0, None),
        ])
        self.assertEqual(len(q), 1)
        self.assertEqual((q[0].usd_per_gpu_hr, q[0].low, q[0].n_offers), (3.0, 2.0, 3))


class ScrapeTest(unittest.TestCase):
    def test_prices_after_label(self):
        html = ("<script>var x='$999'</script><table><tr><td>NVIDIA HGX H100</td><td>8</td>"
                "<td>$64.56</td></tr><tr><td>NVIDIA HGX H200</td><td>$65.12</td></tr></table>")
        text = html_to_text(html)
        self.assertEqual(prices_after(text, "HGX H100", max_prices=1), [64.56])
        self.assertEqual(prices_after(text, "HGX B200"), [])


class BackoffTest(unittest.TestCase):
    def test_backoff(self):
        self.assertEqual(http.backoff_seconds(1), 60)
        self.assertEqual(http.backoff_seconds(4), 480)
        self.assertEqual(http.backoff_seconds(20), 3600)
        self.assertEqual(http.backoff_seconds(1, retry_after=900), 900)


class StoreTest(unittest.TestCase):
    def test_roundtrip(self):
        from gpuprices.models import Quote
        with tempfile.TemporaryDirectory() as d:
            s = Store(os.path.join(d, "p.db"))
            s.save_snapshot("x", [Quote("x", LIVE, "H100 SXM", ON_DEMAND, 2.5)])
            self.assertEqual(s.latest()[0]["usd_per_gpu_hr"], 2.5)
            s.state("x")
            s.mark_fail("x", "boom", 0, stale=True)
            self.assertEqual(s.state("x")["fail_count"], 1)


class ParserTest(unittest.TestCase):
    def test_coreweave(self):
        from gpuprices.sources.scraped import parse_coreweave
        html = ("<div>NVIDIA HGX H100</div><div>On-Demand Price:</div><div>$64.56</div><div>/ Hour</div>"
                "<div>Spot Price:</div><div>$22.24</div><div>/ Hour</div>"
                "<div>NVIDIA GB200 NVL72</div><div>On-Demand Price:</div><div>$55.08</div><div>/ Hour</div>"
                "<div>Spot Price:</div><div>N/A</div><div>/ Hour</div><div>$13.77</div>")
        got = {(q.gpu, q.tier): q.usd_per_gpu_hr for q in parse_coreweave(html)}
        self.assertEqual(got, {("H100 SXM", "on_demand"): 8.07, ("H100 SXM", "spot"): 2.78,
                               ("GB200", "on_demand"): 13.77})

    def test_runpod_jsonld(self):
        from gpuprices.sources.scraped import parse_runpod
        html = ('<script type="application/ld+json">{"@graph": [{"@type": "Product", '
                '"name": "H100 SXM GPU on Runpod", "offers": {"offers": ['
                '{"name": "Community Cloud", "price": "2.69", "priceCurrency": "USD"}, '
                '{"name": "Secure Cloud", "price": "4.39", "priceCurrency": "USD"}]}}]}</script>')
        got = {(q.gpu, q.tier): q.usd_per_gpu_hr for q in parse_runpod(html)}
        self.assertEqual(got, {("H100 SXM", "community"): 2.69, ("H100 SXM", "on_demand"): 4.39})

    def test_oracle(self):
        from gpuprices.sources.listed import parse_oracle
        data = {"items": [
            {"partNumber": "B98415", "displayName": "Compute - GPU - H100", "metricName": "GPU Per Hour",
             "currencyCodeLocalizations": [{"currencyCode": "USD",
                                            "prices": [{"model": "PAY_AS_YOU_GO", "value": 10}]}]},
            {"partNumber": "B111824", "displayName": "NVIDIA AI Enterprise - H100", "metricName": "GPU Per Hour",
             "currencyCodeLocalizations": [{"currencyCode": "USD",
                                            "prices": [{"model": "PAY_AS_YOU_GO", "value": 2.5}]}]}]}
        q = parse_oracle(data)
        self.assertEqual([(x.gpu, x.usd_per_gpu_hr) for x in q], [("H100 SXM", 10.0)])


class EnvTest(unittest.TestCase):
    def test_inline_comment_is_not_a_value(self):
        from pathlib import Path
        from gpuprices.__main__ import load_env_file
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / ".env"
            p.write_text("GPT_TEST_EMPTY=     # a hint\nGPT_TEST_SET=abc  # note\n")
            os.environ.pop("GPT_TEST_EMPTY", None)
            os.environ.pop("GPT_TEST_SET", None)
            load_env_file(p)
            self.assertNotIn("GPT_TEST_EMPTY", os.environ)
            self.assertEqual(os.environ.pop("GPT_TEST_SET"), "abc")


if __name__ == "__main__":
    unittest.main()


class TestPhase3(unittest.TestCase):
    def test_sizes_kept_apart(self):
        from gpuprices.sources import aggregate_offers
        qs = aggregate_offers("vast", "live", [("H100 SXM", "on_demand", 2.0, None, 1),
                                               ("H100 SXM", "on_demand", 3.0, None, 8),
                                               ("H100 SXM", "on_demand", 2.2, None, 1)])
        self.assertEqual(sorted((q.gpus_per_unit, q.n_offers) for q in qs), [(1, 2), (8, 1)])

    def test_new_chips(self):
        from gpuprices.models import normalize_gpu
        for raw, want in [("trn1.32xlarge", "Trainium"), ("inf2.48xlarge", "Inferentia2"),
                          ("Gaudi 3", "Gaudi 3"), ("Trillium", "TPU v6e Trillium"), ("MI355X", "MI355X")]:
            self.assertEqual(normalize_gpu(raw), want)

    def test_gcp_tpu(self):
        from gpuprices.sources.scraped import parse_gcp_tpu
        html = ("<p>Cloud TPU Version</p><p>(per chip-hour)</p><p>Ironwood</p><p>us-central1</p><p>Iowa</p>"
                "<p>$12.00</p><p>TPU v5e</p><p>us-central1</p><p>Iowa</p><p>$1.20</p>")
        got = {q.gpu: q.usd_per_gpu_hr for q in parse_gcp_tpu(html)}
        self.assertEqual(got, {"TPU v7 Ironwood": 12.0, "TPU v5e": 1.2})

    def test_history_buckets(self):
        from gpuprices.app import bucketed
        rows = [{"section": "live", "gpu": "B200", "source": "vast", "provider": None, "tier": "on_demand",
                 "gpus_per_unit": 8, "fetched_at": "2026-01-01T00:10:00+00:00", "usd_per_gpu_hr": 5.0}]
        from datetime import datetime
        t0 = datetime.fromisoformat("2026-01-01T00:00:00+00:00").timestamp()
        out = bucketed(rows, t0, 3600, t0 + 3 * 3600)
        self.assertEqual(list(out.values())[0], [5.0, 5.0, 5.0, 5.0])
