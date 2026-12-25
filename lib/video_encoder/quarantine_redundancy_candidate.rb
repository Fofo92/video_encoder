# frozen_string_literal: true

module VideoEncoder
  # Finds a completed episode export to suggest for manual review.
  class QuarantineRedundancyCandidate
    def initialize(database)
      @database = database
    end

    def call(entry)
      saved = JSON.parse(entry.fetch(:projects))
      return unless saved.one? && obsolete_pairs?(saved)

      output = saved.first.fetch('output')
      identity = episode_identity(output)
      return unless identity

      matches = matching_completed_outputs(output, identity)
      return unless matches.one?

      job = matches.first
      { state: 'possible_redundancy', projects: [], candidate_output: job.fetch(:output_path),
        reason: "Autre encodage achevé à vérifier : #{job.fetch(:output_path)}" }
    end

    def obsolete_pairs?(saved)
      saved.any? && saved.all? do |item|
        item.keys.all? { |key| %w[project output original sha256 output_signature].include?(key) } &&
          item.values_at('project', 'output').all? do |path|
            path.is_a?(String) && !File.exist?(path) && !File.symlink?(path)
          end
      end
    end

    private

    def matching_completed_outputs(output, identity)
      directory = File.dirname(output)
      jobs = @database[:jobs].where(status: 'done').order(Sequel.desc(:id)).select(:id, :output_path)
      matches = jobs.all.select do |job|
        matching_episode_output?(job[:output_path], directory, identity)
      end
      matches.uniq { |job| job[:output_path] }
    end

    def matching_episode_output?(path, directory, identity)
      path.is_a?(String) && File.dirname(path) == directory && episode_identity(path) == identity &&
        File.file?(path) && !File.symlink?(path) && File.size?(path)
    end

    def episode_identity(path)
      return unless File.extname(path).downcase == '.mkv'

      match = File.basename(path, File.extname(path)).match(/\A(S\d+ E\d+) - .+ \(([^()]+)\)\z/i)
      match&.captures&.map(&:downcase)
    end
  end
end
