import unittest

from model_training.stream import DemandConfig, days, profile


class SyntheticStreamTests(unittest.TestCase):
    def test_seeded_profile_is_reproducible_and_covers_three_years(self):
        config = DemandConfig()
        sample = profile(42, config)

        self.assertEqual(sample, profile(42, config))
        self.assertEqual(36, len(sample["months"]))
        self.assertEqual("2026-01", sample["months"][0]["month"])
        self.assertEqual("2028-12", sample["months"][-1]["month"])
        self.assertGreater(sum(row["bookings"] for row in sample["months"]), 0)
        self.assertGreater(sum(row["urgent"] for row in sample["months"]), 0)
        self.assertGreater(sum(row["peak_days"] for row in sample["months"]), 0)

    def test_generated_days_use_ordered_weekday_release_waves(self):
        first = next(days(42, DemandConfig(years=1)))

        self.assertEqual("2026-01-01", first.date.isoformat())
        self.assertLess(first.date.weekday(), 5)
        self.assertEqual([465, 585, 720, 840], [wave.clock for wave in first.waves])
        bookings = [booking for wave in first.waves for booking in wave.jobs]
        identifiers = [booking.id for booking in bookings]
        self.assertEqual(len(identifiers), len(set(identifiers)))
        self.assertTrue(all(booking.day == first.date for booking in bookings))


if __name__ == "__main__":
    unittest.main()
