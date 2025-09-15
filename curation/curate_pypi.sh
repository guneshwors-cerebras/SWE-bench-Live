#!/bin/bash
set -e

PATH=../miniconda3/bin:$PATH

mkdir -p pypi_output

python crawl_pypi.py pypi_output/pypi_github.csv

python filter_repo.py \
    --input_file pypi_output/pypi_github_repos.jsonl \
    --output_file pypi_output/filtered_repos.jsonl \
    --tokens_file tokens.txt \
    --language Python \
    --min_total_pr_issues 100 \
    --min_forks 100 \


mkdir -p job_status

./swe_task_crawling/run_get_tasks_pipeline.sh \
    --repos-jsonl pypi_output/filtered_repos.jsonl \
    --token-file tokens.txt \
    --cutoff-date 20150101 \
    --path-prs pypi_output/prs \
    --path-tasks pypi_output/tasks \
    --output-dir pypi_output/split_jobs


python swe_task_crawling/merge_tasks.py \
  pypi_output/tasks \
  -o pypi_output/raw_tasks.jsonl
