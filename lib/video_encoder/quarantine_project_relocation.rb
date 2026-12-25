# frozen_string_literal: true

require_relative 'quarantine_files'

module VideoEncoder
  # Follow files copied by move-project before their old paths are removed.
  class QuarantineProjectRelocation
    SPECIAL_KEYS = %w[manual_completion copy_origin discard_incomplete_capture redundant_capture].freeze

    def initialize(database)
      @database = database
    end

    def call(project, plan)
      return unless @database.table_exists?(:quarantine_sources)

      destinations = plan.fetch(:files).to_h { |file| file.values_at(:source, :destination) }
      records = @database[:quarantine_sources].where(deleted_at: nil)
      records.each do |entry|
        update_entry(records, entry, project, destinations)
      end
    end

    private

    def update_entry(records, entry, project, destinations)
      saved = JSON.parse(entry.fetch(:projects))
      updated = saved.map { |item| relocate(item, project, destinations) }
      records.where(id: entry.fetch(:id)).update(projects: JSON.generate(updated)) if updated != saved
    rescue JSON::ParserError
      # An unreadable record remains blocked by the quarantine policy.
      nil
    end

    def relocate(item, project, destinations)
      return item unless movable?(item, project, destinations)
      return item unless matching_signatures?(item)

      pair = item.slice('project', 'output')
      updated = item.merge(pair.transform_values { |path| destinations.fetch(path) },
                           'supersedes' => (Array(item['supersedes']) + [pair]).uniq)
      return updated unless item['sha256']

      updated.merge('sha256' => project_digest(updated.fetch('project')),
                    'output_signature' => QuarantineFiles.signature(updated.fetch('output')))
    end

    def movable?(item, project, destinations)
      item.is_a?(Hash) && item['project'] == project && destinations.key?(item['output']) &&
        File.extname(item.fetch('output')).downcase == '.mkv' && !item.keys.intersect?(SPECIAL_KEYS)
    end

    def matching_signatures?(item)
      return true unless item['sha256'] || item['output_signature']

      item['sha256'] == project_digest(item.fetch('project')) &&
        item['output_signature'] == QuarantineFiles.signature(item.fetch('output'))
    end

    def project_digest(path)
      Digest::SHA256.hexdigest(QuarantineFiles.bytes(path))
    end
  end
end
