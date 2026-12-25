# frozen_string_literal: true

require 'time'

module VideoEncoder
  # Only files used in the final timeline contribute to provenance.
  module ExportSources
    module_function

    def call(project)
      return {} unless project['format'] == 'video_encoder.trim_project'

      paths = used_paths(project).uniq
      return {} if paths.empty?

      { 'montage_sources' => paths.map { |path| describe(path) } }
    rescue KeyError, TypeError, ArgumentError, NoMethodError
      {}
    end

    def used_paths(project)
      timeline = project.fetch('timeline')
      case project['version']
      when 1
        timeline.filter_map { |item| item.fetch('source') if item['type'] == 'segment' }
      when 2
        paths = project.fetch('sources').to_h { |source| [source.fetch('id'), source.fetch('path')] }
        timeline.filter_map { |item| paths.fetch(item['source_id']) if item.key?('source_id') }
      else
        []
      end
    end

    def describe(path)
      source = { 'name' => File.basename(path) }
      return source unless File.extname(path).casecmp?('.m2t')

      source.merge('modified_at' => File.mtime(path).utc.iso8601(6))
    rescue SystemCallError
      source
    end
  end
end
