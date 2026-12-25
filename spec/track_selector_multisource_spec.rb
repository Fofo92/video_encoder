# frozen_string_literal: true

require 'spec_helper'

RSpec.describe VideoEncoder::TrackSelector, 'mixed MKV and DVB sources' do
  it 'joins verified English and DVB original audio and retains available subtitles' do
    french = VideoEncoder::Track.new(index: 1, type: :audio, language: 'fra')
    english = VideoEncoder::Track.new(index: 2, type: :audio, language: 'eng')
    dvb_original = VideoEncoder::Track.new(index: 3, type: :audio, language: 'qaa')
    subtitle = VideoEncoder::Track.new(index: 5, type: :subtitle, language: 'fra')
    mkv = VideoEncoder::Media.new(path: 'first.mkv', duration: 100, audio_tracks: [french, english])
    dvb = VideoEncoder::Media.new(
      path: 'capture.m2t', duration: 100, audio_tracks: [french, dvb_original], subtitle_tracks: [subtitle]
    )
    selection = {
      'mode' => 'original_with_subtitles',
      'evidence' => {
        'original_language_evidence' => { 'status' => 'foreign', 'language' => 'en', 'provider' => 'tmdb' }
      }
    }
    fallback = described_class.new
    selector = described_class.for_selection(selection, fallback: fallback)
    original = selector.select_audio_outputs([mkv, dvb]).find { |track| track.role == :original }

    expect(original.track_for(mkv)).to eq(english)
    expect(original.track_for(dvb)).to eq(dvb_original)
    expect(selector.select_subtitle_tracks([mkv, dvb])).to eq(dvb => subtitle)
    expect(fallback.select_audio_outputs([mkv, dvb]).map(&:role)).to eq([:french])
  end
end
