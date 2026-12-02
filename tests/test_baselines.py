import unittest

from model_training.experiment import run_stream
from model_training.stream import DemandConfig


class BaselineTests(unittest.TestCase):
    def test_astar_and_random_consume_the_same_seeded_inputs(self):
        config = DemandConfig(years=1)
        astar = run_stream(config, 60, "astar")
        random = run_stream(config, 60, "random")

        for metric in ("received", "urgent_received", "reported_eta_updates", "peak_days", "operating_days"):
            self.assertEqual(astar[metric], random[metric], metric)
        self.assertEqual(astar["received"], astar["scheduled"] + astar["missed"])
        self.assertEqual(random["received"], random["scheduled"] + random["missed"])


if __name__ == "__main__":
    unittest.main()
