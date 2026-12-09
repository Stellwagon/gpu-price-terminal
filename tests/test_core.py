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


if __name__ == "__main__":
    unittest.main()
