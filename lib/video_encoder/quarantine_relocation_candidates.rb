# frozen_string_literal: true

require_relative 'quarantine_export_replacement'

module VideoEncoder
  # Candidate output paths for a missing quarantine reference.
  module QuarantineRelocationCandidates
    module_function

    def paths(output)
      directory = File.dirname(output)
      moved = directory.sub(%r{\A/videos/Films/Théâtre(?=/|\z)}, '/videos/Théâtre')
      stem = File.basename(output, '.mkv')
      plain = stem.sub(/([^()]+) \(\1\)/, '\1')
      paths = [directory, moved].uniq.product([stem, plain].uniq).map do |folder, title|
        File.join(folder, "#{title}.mkv")
      end
      numbered = numbered_outputs(directory, [stem, plain])
      paths + numbered + [QuarantineExportReplacement.destination(output)].compact
    end

    def numbered_outputs(directory, titles)
      Dir.children(directory).filter_map do |name|
        next unless File.extname(name) == '.mkv'

        title = File.basename(name, '.mkv').sub(/\A[0-9]+ +[-–] +/, '')
        File.join(directory, name) if title != File.basename(name, '.mkv') && titles.include?(title)
      end
    rescue Errno::ENOENT, Errno::ENOTDIR, Errno::EACCES
      []
    end
  end
end
