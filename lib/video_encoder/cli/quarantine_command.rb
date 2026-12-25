# frozen_string_literal: true

require_relative '../quarantine_policy'
require_relative '../quarantine_relocation_repair'

module VideoEncoder
  class CLI
    # JSON output is shared by the desktop view and the maintenance timer.
    class QuarantineCommand
      USAGE = 'Usage: video_encoder quarantine [list | enroll FILE [--project JSON] | sweep [--apply] | ' \
              'repair ID MKV [--apply] | repair-batch [--apply] MKV... | suggest-repairs | declare-redundant ID MKV]'

      def initialize(argv:, database:, root:, output: $stdout)
        @argv = argv
        @policy = QuarantinePolicy.new(database: database, root: root)
        @repair = QuarantineRelocationRepair.new(database: database, root: root)
        @output = output
      end

      def run
        return repair if @argv.first == 'repair'
        return repair_batch if @argv.first == 'repair-batch'
        return report_repairs(@repair.suggestions) if @argv == ['suggest-repairs']

        result = case @argv
                 when [], ['list'] then @policy.list
                 when ['sweep'] then @policy.sweep
                 when ['sweep', '--apply'] then @policy.sweep(apply: true)
                 when ['declare-redundant', @argv[1], @argv[2]] then declare_redundant
                 else
                   enroll
                 end
        @output.puts(JSON.pretty_generate(result))
      rescue StandardError => e
        abort(e.message)
      end

      private

      def declare_redundant
        @policy.declare_redundant(Integer(@argv[1], 10), @argv[2])
      end

      def repair_batch
        outputs = @argv.drop(1)
        apply = outputs.first == '--apply'
        outputs.shift if apply
        abort(USAGE) if outputs.empty?

        report_repairs(@repair.batch(outputs, apply: apply))
      end

      def report_repairs(changes)
        @output.puts(JSON.pretty_generate(format: 'video_encoder.quarantine', version: 1,
                                          entries: [], errors: [], repairs: changes))
      end

      def repair
        valid = @argv.size == 3 || (@argv.size == 4 && @argv.last == '--apply')
        abort(USAGE) unless valid

        change = @repair.call(Integer(@argv[1], 10), @argv[2], apply: @argv.last == '--apply')
        @output.puts(JSON.pretty_generate(format: 'video_encoder.quarantine', version: 1,
                                          entries: [], errors: [], repair: change))
      end

      def enroll
        valid = @argv.first == 'enroll' &&
                (@argv.size == 2 || (@argv.size == 4 && @argv[2] == '--project'))
        abort(USAGE) unless valid

        @policy.enroll(@argv[1], project: @argv[3])
      end
    end
  end
end
