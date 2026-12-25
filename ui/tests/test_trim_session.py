import unittest

from video_encoder_ui.trim_session import (
    SegmentSelection,
    SourceReference,
    TrimSession,
)


class TrimSessionTest(unittest.TestCase):
    def setUp(self):
        self.session = TrimSession()
        self.session.add_source(
            SourceReference(
                identifier="A",
                path="/commun/source-a.m2t"
            )
        )
        self.session.add_source(
            SourceReference(
                identifier="C",
                path="/commun/source-c.m2t"
            )
        )

    def test_preserves_segment_order_across_sources(self):
        first = SegmentSelection(
            source_id="A",
            start_frame=0,
            end_frame=1499
        )
        replacement = SegmentSelection(
            source_id="C",
            start_frame=3000,
            end_frame=4499
        )
        last = SegmentSelection(
            source_id="A",
            start_frame=5000,
            end_frame=7999
        )

        self.session.add_segment(first)
        self.session.add_segment(replacement)
        self.session.add_segment(last)

        self.assertEqual(
            self.session.segments,
            (first, replacement, last)
        )

    def test_disjoint_segments_from_the_same_source_can_be_reordered(self):
        first = self.session.add_segment(SegmentSelection("A", 100, 200))
        second = self.session.add_segment(SegmentSelection("A", 300, 400))

        self.session.move_segment(1, 0)

        self.assertEqual(self.session.segments, (second, first))
        self.assertEqual([row["start_frame"] for row in self.session.to_document()["timeline"]], [300, 100])

    def test_remove_all_segments_from_one_source_keeps_the_sources(self):
        self.session.add_segment(SegmentSelection("A", 100, 200))
        preserved = self.session.add_segment(SegmentSelection("C", 200, 300))
        self.session.add_segment(SegmentSelection("A", 300, 400))

        self.session.remove_source_segments("A")

        self.assertEqual(self.session.segments, (preserved,))
        self.assertEqual([source.identifier for source in self.session.sources], ["A", "C"])

    def test_rejects_a_segment_with_an_unknown_source(self):
        segment = SegmentSelection(
            source_id="unknown",
            start_frame=0,
            end_frame=100
        )

        with self.assertRaisesRegex(
            ValueError,
            "segment source is unknown"
        ):
            self.session.add_segment(segment)

    def test_rejects_incomplete_frame_boundaries(self):
        with self.assertRaisesRegex(
            ValueError,
            "end frame must be after start frame"
        ):
            SegmentSelection(
                source_id="A",
                start_frame=100,
                end_frame=100
            )

    def test_builds_the_trim_session_document(self):
        self.session.add_segment(
            SegmentSelection(
                source_id="A",
                start_frame=0,
                end_frame=1499
            )
        )
        self.session.add_segment(
            SegmentSelection(
                source_id="C",
                start_frame=3000,
                end_frame=4499
            )
        )

        self.assertEqual(
            self.session.to_document(),
            {
                "format": "video_encoder.trim_session",
                "version": 1,
                "sources": [
                    {
                        "id": "A",
                        "path": "/commun/source-a.m2t"
                    },
                    {
                        "id": "C",
                        "path": "/commun/source-c.m2t"
                    }
                ],
                "timeline": [
                    {
                        "source_id": "A",
                        "start_frame": 0,
                        "end_frame": 1499
                    },
                    {
                        "source_id": "C",
                        "start_frame": 3000,
                        "end_frame": 4499
                    }
                ]
            }
        )

    def test_includes_source_inspection_in_document(self):
        session = TrimSession()
        inspection = {
            "duration": 3600
        }

        session.add_source(
            SourceReference(
                identifier="source",
                path="/commun/source-a.m2t",
                inspection=inspection
            )
        )

        self.assertEqual(
            session.to_document()["sources"],
            [
                {
                    "id": "source",
                    "path": "/commun/source-a.m2t",
                    "inspection": inspection
                }
            ]
        )

    def test_removes_a_segment(self):
        segment = SegmentSelection(
            source_id="A",
            start_frame=100,
            end_frame=200
        )
        self.session.add_segment(segment)

        self.session.remove_segment(segment)

        self.assertEqual(
            self.session.segments,
            ()
        )

    def test_clears_all_segments_without_removing_sources(self):
        self.session.add_segment(
            SegmentSelection(
                source_id="A",
                start_frame=100,
                end_frame=200
            )
        )
        self.session.add_segment(
            SegmentSelection(
                source_id="C",
                start_frame=300,
                end_frame=400
            )
        )

        self.session.clear_segments()

        self.assertEqual(
            self.session.segments,
            ()
        )
        self.assertEqual(
            tuple(
                source.identifier
                for source in self.session.sources
            ),
            ("A", "C")
        )

if __name__ == "__main__":
    unittest.main()
