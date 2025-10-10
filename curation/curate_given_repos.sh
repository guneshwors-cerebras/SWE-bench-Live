#!/bin/bash
set -e

PATH=../miniconda3/bin:$PATH

OUTPUT_DIR=given_repo_output

python crawl_github_repos.py $OUTPUT_DIR/input_repos.csv

python filter_repo.py \
    --input_file $OUTPUT_DIR/input_repos_repos.jsonl \
    --output_file $OUTPUT_DIR/filtered_repos.jsonl \
    --tokens_file tokens.txt \
    --language Python \
    --min_total_pr_issues 100 \
    --min_forks 10 \


mkdir -p job_status

./swe_task_crawling/run_get_tasks_pipeline.sh \
    --repos-jsonl $OUTPUT_DIR/filtered_repos.jsonl \
    --token-file tokens.txt \
    --cutoff-date 20150101 \
    --path-prs $OUTPUT_DIR/prs \
    --path-tasks $OUTPUT_DIR/tasks \
    --output-dir $OUTPUT_DIR/split_jobs


python swe_task_crawling/merge_tasks.py \
  $OUTPUT_DIR/tasks \
  -o $OUTPUT_DIR/raw_tasks.jsonl


python append_pr_metadata.py \
  --input_file $OUTPUT_DIR/raw_tasks.jsonl \
  --output_file $OUTPUT_DIR/raw_tasks_with_metadata.jsonl \

