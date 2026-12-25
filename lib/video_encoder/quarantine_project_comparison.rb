# frozen_string_literal: true

require_relative 'quarantine_files'

module VideoEncoder
  # Compare saved trim projects without discarding differences that affect the export.
  module QuarantineProjectComparison
    module_function

    def equivalent?(old_path, new_path)
      canonical(QuarantineFiles.document(old_path)) == canonical(QuarantineFiles.document(new_path))
    end

    def canonical(project)
      return project unless project.values_at('format', 'version') == ['video_encoder.trim_project', 2]

      project_id = project.delete('project_id')
      drop_scope_identity(project, project_id) if project_id.is_a?(String)
      drop_inspection_dates(project['sources'])
      vidb = project['vidb']
      if vidb.is_a?(Hash)
        vidb.delete('project_id') if vidb['project_id'] == project_id
        vidb.delete('binding_token')
        vidb.delete('selection_url')
      end
      project
    end

    def drop_scope_identity(value, project_id)
      case value
      when Hash
        scope = value['scope']
        scope.delete('project_id') if scope.is_a?(Hash) && scope['project_id'] == project_id
        value.each_value { |child| drop_scope_identity(child, project_id) }
      when Array
        value.each { |child| drop_scope_identity(child, project_id) }
      end
    end

    def drop_inspection_dates(value)
      case value
      when Hash
        value.delete('inspected_at')
        value.each_value { |child| drop_inspection_dates(child) }
      when Array
        value.each { |child| drop_inspection_dates(child) }
      end
    end
  end
end
