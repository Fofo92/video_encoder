# frozen_string_literal: true

module VideoEncoder
  # Read either layout. Ambiguous receipts must never become a missing receipt.
  module ExportReceiptPath
    SUFFIX = '.video_encoder-export.json'

    module_function

    def adjacent(output)
      "#{output}#{SUFFIX}"
    end

    def hidden(output)
      File.join(File.dirname(output), '.video_encoder', File.basename(adjacent(output)))
    end

    def archived(manifest, output)
      keys = [adjacent(output), hidden(output)].select { |key| manifest.key?(key) }
      manifest[keys.first] if keys.one?
    end

    def resolve(output, error: ArgumentError)
      visible = adjacent(output)
      stored = hidden(output)
      directory = File.dirname(stored)
      validate_directory(directory)
      found = [visible, stored].select { |path| regular?(path) }
      raise ArgumentError, "Deux reçus pour #{output}" if found.size > 1

      found.first || visible
    rescue ArgumentError, SystemCallError => e
      raise error, e.message
    end

    def validate_directory(directory)
      return if File.lstat(directory).directory?

      raise ArgumentError, "Dossier de reçus non sûr : #{directory}"
    rescue Errno::ENOENT
      nil
    end

    def regular?(path)
      return true if File.lstat(path).file?

      raise ArgumentError, "Reçu non régulier : #{path}"
    rescue Errno::ENOENT
      false
    end
  end
end
