# frozen_string_literal: true

module VideoEncoder
  # Selects audio and subtitles according to the validated project version.
  class TrackSelector
    FRENCH_CODES = %w[fra fre].freeze
    ORIGINAL_VERSION_CODES = %w[qaa].freeze

    def self.for_selection(selection, fallback:)
      evidence = selection&.fetch('evidence', nil)
      evidence = evidence['original_language_evidence'] if evidence.is_a?(Hash)
      english = evidence.is_a?(Hash) && evidence.values_at('status', 'language', 'provider') == %w[foreign en tmdb]
      mode = selection&.fetch('mode', nil)
      original_mode = %w[original_with_subtitles original_without_subtitles].include?(mode)
      return for_mode(mode, fallback:) unless english && original_mode

      new(forced_only: mode == 'original_without_subtitles', original_codes: %w[qaa eng en])
    end

    def self.for_mode(mode, fallback:)
      case mode
      when 'silent' then new(silent: true, skip_subtitles: true)
      when 'french_only' then new(french_only: true)
      when 'french_with_burned_subtitles' then new(french_only: true, skip_subtitles: true)
      when 'original_without_subtitles' then new(forced_only: true)
      else fallback
      end
    end

    def initialize(french_only: false, forced_only: false, skip_subtitles: false,
                   original_codes: ORIGINAL_VERSION_CODES, silent: false)
      @silent = silent
      @french_only = french_only
      @forced_only = forced_only
      @skip_subtitles = skip_subtitles
      @original_codes = original_codes
    end

    def select(media)
      {
        video: media.video_tracks.first,
        audio: select_audio(media.audio_tracks),
        subtitles: select_subtitles(media)
      }
    end

    def select_audio_outputs(media_sources)
      french = build_audio_output(media_sources, :french) do |track|
        french?(track)
      end

      return [french || soundtrack_output(media_sources)] if @silent

      if @french_only
        raise ArgumentError, 'Aucune piste audio française disponible pour chaque source.' unless french

        return [french]
      end

      original = build_audio_output(media_sources, :original) do |track|
        original_version?(track)
      end

      [french, original].compact
    end

    def select_video_tracks(media_sources)
      media_sources.to_h do |media|
        [media, media.video_tracks.first]
      end
    end

    def select_subtitle_tracks(media_sources)
      return {} if @skip_subtitles
      return {} unless @french_only || complete_original_audio?(media_sources)

      media_sources.each_with_object({}) do |media, tracks_by_source|
        subtitle = select_subtitles(media).first

        tracks_by_source[media] = subtitle if subtitle
      end
    end

    private

    def complete_original_audio?(media_sources)
      media_sources.all? do |media|
        usable = media.audio_tracks.reject(&:visual_impaired)

        usable.any? { |track| original_version?(track) }
      end
    end

    def special_audio?(track)
      SPECIAL_AUDIO_CODES.include?(track.language)
    end

    def select_audio(tracks)
      usable = tracks.reject(&:visual_impaired)

      french = usable.find { |track| french?(track) }
      return [french || usable.first].compact if @silent
      return [french].compact if @french_only

      original = usable.find { |track| original_version?(track) }

      [french, original].compact.uniq
    end

    def select_subtitles(media)
      return [] if @skip_subtitles

      return forced_subtitles(media) if @french_only || @forced_only

      original_audio = select_audio(media.audio_tracks).find { |track| !french?(track) }

      return [] unless original_audio

      media.subtitle_tracks.select do |track|
        french?(track) && !track.hearing_impaired
      end
    end

    def french?(track)
      FRENCH_CODES.include?(track.language)
    end

    def forced_subtitles(media)
      media.subtitle_tracks.select { |track| french?(track) && track.forced && !track.hearing_impaired }
    end

    def original_version?(track)
      @original_codes.include?(track.language)
    end

    def soundtrack_output(media_sources)
      tracks = media_sources.to_h do |media|
        usable = media.audio_tracks.reject(&:visual_impaired)
        [media, usable.find { |track| french?(track) } || usable.first]
      end
      raise ArgumentError, 'Bande-son manquante pour une source du film muet.' if tracks.value?(nil)

      AudioOutputTrack.new(role: :original, tracks_by_source: tracks)
    end

    def build_audio_output(media_sources, role, &predicate)
      tracks = media_sources.map do |media|
        usable = media.audio_tracks.reject(&:visual_impaired)

        usable.find(&predicate)
      end

      return unless tracks.all?

      AudioOutputTrack.new(
        role: role,
        tracks_by_source: media_sources.zip(tracks).to_h
      )
    end
  end
end
