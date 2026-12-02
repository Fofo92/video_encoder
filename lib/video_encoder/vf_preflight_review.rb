# frozen_string_literal: true

require 'json'
require 'open3'

module VideoEncoder
  # Exact audio comparison with a conservative subtitle-absence check.
  class VfPreflightReview
    EMPTY_HASH = 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855'

    def initialize(executor: Open3)
      @executor = executor
    end

    def call(project_path)
      bytes = File.read(project_path)
      selection = JSON.parse(bytes)['track_selection']
      return false unless requested?(selection)

      project = TrimProjectLoader.new(media_probe: MediaProbe.new).load(bytes)
      compare_project(project, TrackSelector.new)
    rescue ArgumentError, KeyError, TypeError, IOError, SystemCallError, JSON::ParserError
      false
    end

    private

    def requested?(selection)
      selection.is_a?(Hash) && selection['mode'] == 'original_with_subtitles' &&
        selection.dig('evidence', 'review_vf') == true
    end

    def compare_project(project, selector)
      sources = project.segments.map(&:source).uniq
      return false if sources.empty?

      french, original = selector.select_audio_outputs(sources)
      return false unless original&.role == :original
      return false unless subtitles_empty?(selector.select_subtitle_tracks(sources))

      video = selector.select_video_tracks(sources)
      project.segments.all? do |segment|
        tracks = [french.track_for(segment.source), original.track_for(segment.source)]
        tracks.last.language == 'qaa' && identical_audio?(segment, video.fetch(segment.source).frame_rate, tracks)
      end
    end

    def subtitles_empty?(selected)
      selected.all? do |source, track|
        output, diagnostic, status = @executor.capture3(
          'ffprobe', '-v', 'error', '-select_streams', track.index.to_s, '-count_packets',
          '-show_entries', 'stream=nb_read_packets', '-of', 'default=nw=1:nk=1', source.path.to_s
        )
        status.success? && diagnostic.empty? && %w[N/A 0].include?(output.strip)
      end
    end

    def identical_audio?(segment, rate, tracks)
      output, diagnostic, status = @executor.capture3(*audio_command(segment, rate, tracks))
      return false unless status.success? && diagnostic.empty?

      hashes = output.lines.filter_map { |line| line[/\A\d+,a,SHA256=([a-f0-9]{64})\s*\z/, 1] }
      hashes.size == 2 && hashes.uniq.one? && hashes.first != EMPTY_HASH
    end

    def audio_command(segment, rate, tracks)
      start = Rational(segment.start_frame, 1) / rate
      duration = Rational(segment.end_frame - segment.start_frame + 1, 1) / rate
      mapping = tracks.flat_map { |track| ['-map', "0:#{track.index}"] }
      ['ffmpeg', '-v', 'error', '-nostdin', '-ss', format('%.9f', start), '-i', segment.source.path.to_s,
       '-t', format('%.9f', duration), *mapping, '-c:a', 'pcm_s16le', '-f', 'streamhash', '-hash', 'sha256', '-']
    end
  end
end
