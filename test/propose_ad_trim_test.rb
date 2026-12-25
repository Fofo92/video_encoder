# frozen_string_literal: true

require 'minitest/autorun'
require 'tmpdir'
require_relative '../script/propose_ad_trim'

class ProposeAdTrimTest < Minitest::Test
  def report
    cuts = [[20, 29], [60, 69]]
    {
      'format' => 'video_encoder.6ter_boundary_hypotheses', 'version' => 3,
      'source' => '/capture.m2t', 'decoded_frames' => 100,
      'candidates' => cuts.each_with_index.flat_map do |(a, b), i|
        [
          { 'id' => (i * 2) + 1, 'status' => 'departure_hypothesis', 'boundary_frame' => a },
          { 'id' => (i * 2) + 2, 'status' => 'return_hypothesis', 'boundary_frame' => b + 1 }
        ]
      end,
      'advertising_interval_hypotheses' => cuts.each_with_index.map do |(a, b), i|
        { 'excluded_start_frame' => a, 'excluded_end_frame_inclusive' => b,
          'departure_candidate' => (i * 2) + 1, 'return_candidate' => (i * 2) + 2 }
      end
    }
  end

  def kept(document)
    document.fetch('timeline').flat_map { |segment| (segment['start_frame']..segment['end_frame']).to_a }
  end

  def test_retains_exact_complement_without_dropping_or_duplicating_images
    frames = kept(AdTrimProposal.build(report))
    assert_equal((0...100).to_a - (20..29).to_a - (60..69).to_a, frames)
    assert_equal frames.uniq, frames
  end

  def test_manual_outer_bounds_are_intersected_with_retained_ranges
    assert_equal((25..65).to_a - (20..29).to_a - (60..69).to_a,
                 kept(AdTrimProposal.build(report, first: 25, last: 65)))
  end

  def test_preserves_unpaired_margin_candidates
    data = report
    data['candidates'] << { 'id' => 5, 'status' => 'departure_hypothesis', 'boundary_frame' => 90 }
    assert_includes kept(AdTrimProposal.build(data)), 90
  end

  def test_rejects_interval_candidate_disagreement
    data = report
    data['candidates'][0]['boundary_frame'] = 21
    assert_raises(ArgumentError) { AdTrimProposal.build(data) }
  end

  def test_rejects_out_of_range_and_overlapping_cuts
    [100, 65].each do |ending|
      data = report
      data['advertising_interval_hypotheses'][0]['excluded_end_frame_inclusive'] = ending
      data['candidates'][1]['boundary_frame'] = ending + 1
      assert_raises(ArgumentError) { AdTrimProposal.build(data) }
    end
  end

  def test_rejects_unresolved_candidates
    data = report
    data['candidates'][0]['status'] = 'needs_review'
    assert_raises(ArgumentError) { AdTrimProposal.build(data) }
  end

  def test_rejects_invalid_outer_bounds
    [[-1, 99], [0, 100], [70, 70]].each do |first, last|
      assert_raises(ArgumentError) { AdTrimProposal.build(report, first: first, last: last) }
    end
  end

  def test_rejects_report_for_another_source_before_creating_output
    Dir.mktmpdir do |directory|
      source = File.join(directory, 'source.m2t')
      other = File.join(directory, 'other.m2t')
      path = File.join(directory, 'report.json')
      output = File.join(directory, 'proposal.json')
      File.write(source, 'source')
      File.write(other, 'other')
      File.write(path, JSON.generate(report.merge('source' => source)))
      error = assert_raises(ArgumentError) do
        AdTrimProposal.run(['--report', path, '--output', output, '--expected-source', other])
      end
      assert_match(/different source/, error.message)
      refute File.exist?(output)
      refute File.exist?("#{output}.review.json")
    end
  end
end
