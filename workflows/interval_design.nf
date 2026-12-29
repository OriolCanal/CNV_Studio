nextflow.enable.dsl = 2

params.interval_list = null
params.reference = null
params.mappability_track = null
params.segmental_duplication_track = null
params.outdir = 'results'
params.gatk_image = null
params.mock = false
params.mock_annotation_tsv = null

process ANNOTATE_INTERVALS {
    tag 'GATK AnnotateIntervals'
    label 'gatk_annotation'
    container params.gatk_image

    input:
    path interval_list
    path reference
    val mappability_track
    val segmental_duplication_track

    output:
    path 'gatk_annotated_intervals.tsv', emit: annotation
    path 'gatk.log', emit: log
    path 'gatk-version.txt', emit: version

    script:
    def trackArgs = []
    if (mappability_track) trackArgs << "--mappability-track ${mappability_track.toString().inspect()}"
    if (segmental_duplication_track) trackArgs << "--segmental-duplication-track ${segmental_duplication_track.toString().inspect()}"
    """
    set -euo pipefail
    gatk --version > gatk-version.txt
    gatk AnnotateIntervals \\
      -R ${reference.toString().inspect()} \\
      -L ${interval_list.toString().inspect()} \\
      --interval-merging-rule OVERLAPPING_ONLY \\
      ${trackArgs.join(' ')} \\
      -O gatk_annotated_intervals.tsv > gatk.log 2>&1
    """
}

process MOCK_ANNOTATE_INTERVALS {
    tag 'MOCK external GATK process'

    input:
    path mock_annotation_tsv

    output:
    path 'gatk_annotated_intervals.tsv', emit: annotation
    path 'mock-gatk.log', emit: log
    path 'gatk-version.txt', emit: version

    script:
    """
    cp ${mock_annotation_tsv.toString().inspect()} gatk_annotated_intervals.tsv
    printf '%s\\n' 'MOCK ONLY: GATK was not executed; annotation values come from the supplied test fixture.' > mock-gatk.log
    printf '%s\\n' 'MOCK_GATK_NOT_RUN' > gatk-version.txt
    """
}

process PUBLISH_WORKFLOW_OUTPUTS {
    tag 'publish interval annotation manifest'
    publishDir params.outdir, mode: 'copy'

    input:
    path annotation_tsv
    path process_log
    path tool_version
    val mock_mode

    output:
    path 'annotated_intervals.tsv', emit: annotation
    path 'gatk.log', emit: log
    path 'gatk-version.txt', emit: version
    path 'workflow-manifest.json', emit: manifest

    script:
    """
    set -euo pipefail
    cp '${annotation_tsv}' annotated_intervals.tsv
    cp '${process_log}' gatk.log
    printf '{\"mock\":%s,\"executor\":\"local\",\"nextflow_version\":\"%s\",\"gatk_version_file\":\"gatk-version.txt\",\"annotation_file\":\"annotated_intervals.tsv\",\"log_file\":\"gatk.log\"}\\n' '${mock_mode}' '${nextflow.version}' > workflow-manifest.json
    """
}

workflow {
    if (!params.mock && (!params.interval_list || !params.reference || !params.gatk_image)) {
        error 'Real annotation requires --interval_list, --reference, and --gatk_image.'
    }
    if (!params.mock && (!params.cpus || !params.memory || !params.time || !params.max_forks || !params.queue_size)) {
        error 'Real annotation requires explicit --cpus, --memory, --time, --max_forks, and --queue_size local resource limits.'
    }
    if (params.mock && !params.mock_annotation_tsv) {
        error 'Mock mode requires an explicit --mock_annotation_tsv test fixture.'
    }

    if (params.mock) {
        MOCK_ANNOTATE_INTERVALS(file(params.mock_annotation_tsv))
        PUBLISH_WORKFLOW_OUTPUTS(MOCK_ANNOTATE_INTERVALS.out.annotation,
                                 MOCK_ANNOTATE_INTERVALS.out.log,
                                 MOCK_ANNOTATE_INTERVALS.out.version, true)
    } else {
        ANNOTATE_INTERVALS(
            file(params.interval_list), file(params.reference),
            params.mappability_track ?: null,
            params.segmental_duplication_track ?: null
        )
        PUBLISH_WORKFLOW_OUTPUTS(ANNOTATE_INTERVALS.out.annotation,
                                 ANNOTATE_INTERVALS.out.log,
                                 ANNOTATE_INTERVALS.out.version, false)
    }
}
