# frozen_string_literal: true

require 'pathname'

module VideoEncoder
  # Renders elementary media streams from an MLT project.
  class MltRenderer
    class RenderFailed < StandardError; end

    def initialize(runner:, parallel_runner: ParallelCommandRunner.new)
      @runner = runner
      @parallel_runner = parallel_runner
    end

    def render_video(project_path:, output_path:)
      runner.run(
        *melt_command(project_path, output_path),
        'vcodec=libx265',
        'crf=24',
        'preset=medium',
        'an=1',
        chdir: File.dirname(project_path)
      )

      validate_output!(output_path)
    end

    def render_audio(project_path:, output_path:)
      runner.run(*audio_command(project_path, output_path), chdir: File.dirname(project_path))

      validate_output!(output_path)
    end

    def render_audio_batch(inputs)
      commands = inputs.map do |input|
        project_path = input.fetch(:project_path)
        {
          argv: audio_command(project_path, input.fetch(:output_path)),
          options: { chdir: File.dirname(project_path) },
          log_path: "#{input.fetch(:output_path)}.log"
        }
      end
      @parallel_runner.run(commands, limit: 2)
      inputs.each { |input| validate_output!(input.fetch(:output_path)) }
    end

    private

    attr_reader :runner

    def audio_command(project_path, output_path)
      [*melt_command(project_path, output_path), 'acodec=aac', 'ab=160k', 'vn=1']
    end

    def melt_command(project_path, output_path)
      # MLT can misinterpret special characters in the absolute project path.
      directory = Pathname.new(File.expand_path(File.dirname(project_path)))
      output = Pathname.new(File.expand_path(output_path)).relative_path_from(directory)
      ['melt-7', '-progress2', "./#{File.basename(project_path)}", '-consumer', "avformat:./#{output}"]
    end

    def validate_output!(output_path)
      return if File.file?(output_path) && !File.empty?(output_path)

      raise RenderFailed,
            "melt did not create output: #{output_path}"
    end
  end
end
