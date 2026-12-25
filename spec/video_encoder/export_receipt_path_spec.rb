# frozen_string_literal: true

require 'tmpdir'
require_relative '../../lib/video_encoder/export_receipt_path'

RSpec.describe VideoEncoder::ExportReceiptPath do
  it 'the same receipt can be read in either location without accepting duplicates' do
    Dir.mktmpdir do |dir|
      video = File.join(dir, "L'école.mkv")
      visible = described_class.adjacent(video)
      hidden = described_class.hidden(video)
      File.write(visible, '{}')
      expect(described_class.resolve(video)).to eq(visible)
      Dir.mkdir(File.dirname(hidden))
      File.rename(visible, hidden)
      expect(described_class.resolve(video)).to eq(hidden)
      File.write(visible, '{}')
      expect { described_class.resolve(video) }.to raise_error(ArgumentError)
    end
  end

  it 'a symbolic receipt directory cannot redirect reads' do
    Dir.mktmpdir do |dir|
      File.symlink(dir, File.join(dir, '.video_encoder'))
      expect { described_class.resolve(File.join(dir, 'film.mkv')) }.to raise_error(ArgumentError)
    end
  end

  it 'archived receipts must have a unique original location' do
    video = '/videos/film.mkv'
    manifest = { described_class.hidden(video) => 'archived' }
    expect(described_class.archived(manifest, video)).to eq('archived')
    manifest[described_class.adjacent(video)] = 'other'
    expect(described_class.archived(manifest, video)).to be_nil
  end
end
