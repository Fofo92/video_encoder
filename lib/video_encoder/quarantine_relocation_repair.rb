# frozen_string_literal: true

require_relative 'quarantine_ledger'
require_relative 'quarantine_export_replacement'
require_relative 'quarantine_project_comparison'
require_relative 'quarantine_relocation_candidates'

module VideoEncoder
  # Restore an exact association after a project and its export have moved.
  class QuarantineRelocationRepair
    SPECIAL_KEYS = %w[manual_completion copy_origin supersedes discard_incomplete_capture].freeze

    def initialize(database:, root:)
      @database = database
      @root = root
    end

    def call(id, output, apply: false)
      ledger = QuarantineLedger.new(database: @database, root: @root)
      ledger.synchronize { repair(ledger, id, output, apply) }
    end

    def batch(outputs, apply: false)
      ledger = QuarantineLedger.new(database: @database, root: @root)
      outputs.uniq.map { |output| repair_output(ledger, output, apply) }
    end

    def suggestions
      ledger = QuarantineLedger.new(database: @database, root: @root)
      evidence = QuarantineEvidence.new(@database)
      outputs = ledger.entries.flat_map { |entry| candidates(entry) + completed_outputs(entry, evidence) }
      changes = batch(outputs.uniq)
      counts = changes.filter_map { |change| change[:id] }.tally
      changes.each do |change|
        change[:error] = 'Plusieurs résultats vérifiés : choisis le MKV.' if counts.fetch(change[:id], 0) > 1
      end
    end

    private

    def candidates(entry)
      JSON.parse(entry.fetch(:projects)).flat_map do |item|
        output = item['output']
        next [] unless output.is_a?(String) && output.end_with?('.mkv') && absent?(output)

        QuarantineRelocationCandidates.paths(output).select { |path| File.file?("#{path}.video_encoder-export.json") }
      end
    end

    def completed_outputs(entry, evidence)
      original, path = entry.values_at(:original, :path)
      projects = JSON.parse(entry.fetch(:projects))
      displaced_projects = projects.filter_map do |item|
        output = item['output']
        item['project'] if output.is_a?(String) && absent?(output)
      end
      evidence.associations(original, path).filter_map do |item|
        output = item['output']
        output if displaced_projects.include?(item['project']) && export_with_receipt?(output)
      end
    rescue QuarantinePolicyError
      []
    end

    def export_with_receipt?(output)
      output.is_a?(String) && File.file?(output) && File.file?("#{output}.video_encoder-export.json")
    end

    def repair_output(ledger, output, apply)
      details = { output: output }
      ledger.synchronize do
        receipt = QuarantineFiles.document("#{output}.video_encoder-export.json")
        details[:project] = receipt['project_path']
        details[:sources] = QuarantineFiles.sources(details[:project])
        matches = matching_entries(ledger.entries, output, receipt)
        details[:captures] = matches.map { |entry| entry.slice(:id, :path) }
        entry = matching_entry(matches, details[:sources])
        details.merge(repair(ledger, entry[:id], output, apply))
      end
    rescue QuarantinePolicyError, JSON::ParserError, SystemCallError, KeyError => e
      details.merge(error: e.message)
    end

    def matching_entries(entries, output, receipt)
      previous = receipt['previous_output_path']
      entries.select do |entry|
        projects = JSON.parse(entry.fetch(:projects))
        if previous.is_a?(String)
          projects.any? { |item| item['output'] == previous }
        else
          projects.any? { |item| inferred_previous?(item, output, receipt['project_path']) }
        end
      end
    end

    def matching_entry(matches, sources)
      return matches.first if matches.one?

      if matches.empty?
        raise QuarantinePolicyError, 'Aucune entrée ne correspond : recherche le titre dans la liste de quarantaine.'
      end

      matching_sources = matches.select { |entry| sources.intersect?(entry.values_at(:original, :path)) }
      return matching_sources.first if matching_sources.one?

      raise QuarantinePolicyError, 'Plusieurs captures possibles : compare leurs chemins avec les sources du projet.'
    end

    def repair(ledger, id, output, apply)
      entry = ledger.entries.find { |item| item[:id] == id }
      raise QuarantinePolicyError, 'Entrée active introuvable.' unless entry

      source = checked_source(ledger, entry)
      projects = JSON.parse(entry.fetch(:projects))
      change, checked = checked_replacement(entry, source, projects, output)
      ledger.remember(entry, checked) if apply
      change.merge(id: id, path: source, delete_after: entry.fetch(:delete_after))
    end

    def checked_source(ledger, entry)
      source = ledger.validate_path(entry.fetch(:path))
      unchanged = JSON.parse(entry.fetch(:signature)) == QuarantineFiles.signature(source)
      unless unchanged && absent?(entry.fetch(:original))
        raise QuarantinePolicyError, 'La capture a changé ou son emplacement initial est occupé.'
      end

      source
    end

    def checked_replacement(entry, source, projects, output)
      original = entry.fetch(:original)
      evidence = QuarantineEvidence.new(@database)
      verifier = QuarantineExportReplacement.new(evidence, original, source)
      change = replace_pair(projects, output, verifier)
      [change, evidence.check(original, source, projects)]
    end

    def replace_pair(projects, output, verifier)
      receipt = QuarantineFiles.document("#{output}.video_encoder-export.json")
      previous = previous_pair(projects, previous_output(projects, output, receipt))
      project = receipt['project_path']
      duplicate_project = validate_project(previous.fetch('project'), project)
      change = { old_project: previous.fetch('project'), old_output: previous.fetch('output'),
                 project: project, output: output }
      replacement = previous.except('sha256', 'output_signature').merge('project' => project, 'output' => output)
      replace_references(projects, previous, replacement, verifier)
      if !receipt['previous_output_path'].is_a?(String) || duplicate_project
        previous['supersedes'] ||= [{ 'project' => change[:old_project], 'output' => change[:old_output] }]
      end
      change
    end

    def replace_references(projects, previous, replacement, verifier)
      final = projects.reject { |item| item.equal?(previous) }.select { |item| item['output'] == replacement['output'] }
      unless final.empty?
        unless final.one? && final.first['project'] == replacement['project']
          raise QuarantinePolicyError, 'Le couple à remplacer est ambigu.'
        end
        raise QuarantinePolicyError, 'Validation spéciale à examiner.' if final.first.keys.intersect?(SPECIAL_KEYS)

        merge_final_reference(previous, final.first, replacement, verifier)
        projects.delete(final.first)
      end
      previous.replace(replacement)
    end

    def merge_final_reference(previous, final, replacement, verifier)
      old_output = previous.fetch('output')
      output = replacement.fetch('output')
      if QuarantineExportReplacement.destination(old_output) == output
        replacement['supersedes'] = verifier.superseded(previous, final, output)
      else
        replacement.merge!(final.slice('sha256', 'output_signature'))
        replacement['supersedes'] = [previous.slice('project', 'output')]
      end
    end

    def previous_output(projects, output, receipt)
      previous = receipt['previous_output_path']
      return previous if previous.is_a?(String)

      matches = projects.filter_map do |item|
        path = item['output']
        path if inferred_previous?(item, output, receipt['project_path'])
      end
      return matches.first if matches.one?

      raise QuarantinePolicyError, 'Ancien MKV indéterminé : compare le projet et les références de la capture.'
    end

    def inferred_previous?(item, output, project)
      path = item['output']
      return false unless path.is_a?(String) && path.end_with?('.mkv') && absent?(path)

      item['project'] == project || QuarantineRelocationCandidates.paths(path).include?(output)
    end

    def previous_pair(projects, previous_output)
      unless previous_output.is_a?(String) && absent?(previous_output)
        raise QuarantinePolicyError, 'Le reçu doit désigner un ancien MKV dont le chemin est absent.'
      end

      matches = projects.select { |item| item['output'] == previous_output && item['project'].is_a?(String) }
      raise QuarantinePolicyError, 'Le reçu ne désigne pas un ancien couple unique.' unless matches.one?

      item = matches.first
      raise QuarantinePolicyError, 'Validation spéciale à examiner.' if item.keys.intersect?(SPECIAL_KEYS)

      item
    end

    def validate_project(old_project, project)
      QuarantineFiles.regular(project)
      return false if old_project == project || absent?(old_project)
      return true if QuarantineProjectComparison.equivalent?(old_project, project)

      raise QuarantinePolicyError, "Projets différents. Ancien : #{old_project}\nCandidat : #{project}"
    end

    def absent?(path)
      !File.exist?(path) && !File.symlink?(path)
    end
  end
end
