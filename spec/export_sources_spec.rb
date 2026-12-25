# frozen_string_literal: true

require 'spec_helper'
require 'video_encoder/export_sources'

RSpec.describe VideoEncoder::ExportSources do
  it 'retains only used files in montage order and tolerates a missing capture' do
    sources = [{ 'id' => 'a', 'path' => '/archive/A.m4v' }, { 'id' => 'b', 'path' => '/missing/B.m2t' },
               { 'id' => 'c', 'path' => '/archive/C.m4v' }]
    project = { 'format' => 'video_encoder.trim_project', 'version' => 2, 'sources' => sources,
                'timeline' => %w[b a b].map { |id| { 'source_id' => id } } }
    expect(described_class.call(project)['montage_sources']).to eq([{ 'name' => 'B.m2t' }, { 'name' => 'A.m4v' }])
  end
end
