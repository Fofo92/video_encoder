# frozen_string_literal: true

require_relative 'quarantine_files'
require_relative 'removed_output_reference'

module VideoEncoder
  # Prove which obsolete queue references belonged to the export replaced in place.
  class QuarantineExportReplacement
    SUFFIX = / - réencodage VMST\.mkv\z/i

    def self.destination(output)
      output.sub(SUFFIX, '.mkv') if output.match?(SUFFIX)
    end

    def initialize(evidence, original, source)
      @evidence = evidence
      @original = original
      @source = source
    end

    def superseded(previous, final, output)
      paths = final.slice('project', 'output')
      unless self.class.destination(previous.fetch('output')) == output && paths.values.all?(String)
        raise QuarantinePolicyError, 'Le remplacement sur place ne correspond pas au réencodage VMST attendu.'
      end

      [previous.slice('project', 'output'), *archived_pairs(paths)]
    end

    private

    def archived_pairs(paths)
      @evidence.associations(@original, @source).filter_map do |item|
        output = item.fetch('output')
        next if File.exist?(output) || File.symlink?(output)

        item.slice('project', 'output') if archived_from?(item, paths)
      end
    end

    def archived_from?(item, paths)
      directory = File.dirname(item.fetch('output'))
      trash = File.join(File.dirname(paths.fetch('output')), '.video_encoder_trash')
      return false unless File.dirname(directory) == trash && File.dirname(item.fetch('project')) == directory
      return false if File.symlink?(directory) || File.symlink?(trash)

      manifest = QuarantineFiles.document(File.join(directory, 'manifest.json'))
      project, output = paths.values_at('project', 'output')
      return false unless manifest[project] == item.fetch('project')

      archived_output = manifest[output] || RemovedOutputReference.new.call(manifest, [project, output], directory)
      archived_output == item.fetch('output')
    end
  end
end
