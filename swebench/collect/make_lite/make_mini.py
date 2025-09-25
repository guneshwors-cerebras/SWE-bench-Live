from criteria import (
    contains_git_commit_hash,
    contains_hyperlinks,
    contains_image,
    contains_issue_reference,
    contains_non_modified_files,
    contains_pytest_match_arg,
    leq_n_files,
    leq_n_hunks,
    leq_n_words,
    leq_n_code_lines,

)
from datasets import load_dataset, disable_caching, DatasetDict, IterableDatasetDict, Dataset
import itertools
import os
import json
import datetime

disable_caching()


def read_jsonl(file_path):
    """Reads a JSONL file and yields each line as a dictionary."""
    with open(file_path, 'r') as f:
        for line in f:
            yield json.loads(line)


def default_json_serializer(obj):
    """JSON serializer for objects not serializable by default json code"""
    if isinstance(obj, datetime.datetime):
        return obj.isoformat()
    raise TypeError ("Type %s not serializable" % type(obj))


def filter_problem_statement(instance):
    problem_statement = instance["problem_statement"]
    repo = instance["repo"]
    if (
        leq_n_words(problem_statement, 40)
        or contains_hyperlinks(problem_statement, repo)
        or contains_issue_reference(problem_statement, repo)
        or contains_git_commit_hash(problem_statement)
        or contains_image(problem_statement)
    ):
        return False
    return True


def filter_patch(instance):
    patch_text = instance["patch"]
    if (
        contains_non_modified_files(patch_text)
        or leq_n_files(patch_text, 4)
        or leq_n_hunks(patch_text, 4)
        or leq_n_code_lines(patch_text, 50)
    ):
        return False
    return True


def filter_patch_test(instance):
    patch_text = instance["test_patch"]
    if contains_pytest_match_arg(patch_text):
        return False
    return True


def apply_filters_streaming(dset, filters, name=""):
    print(f"Applying filters to streaming dataset", end="")
    if name:
        print(f" for {name}.")
    else:
        print(".")
    for _filter in filters:
        dset = dset.filter(_filter)
        print(f"Applied filter: {_filter.__name__}")
    return dset


def take_subset_streaming(dset, n, name="", seed=None):
    print(f"Taking subset of {n} instances", end="")
    if name:
        print(f" for {name}.")
    else:
        print(".")

    # For streaming datasets, we need to collect instances first
    if seed is not None:
        dset = dset.shuffle(seed=seed)

    # Take first n instances
    instances = list(itertools.islice(dset, n))
    print(f"Sampled {len(instances)} instances.")

    return instances


if __name__ == "__main__":
    # Load the local dataset in streaming mode
    data_files = "/net/extradisks0/srv/nfs/guneshwors-extra-data/github_diff/raw_tasks_with_metadata_restructured.jsonl"  # Update this path
    # data_files = "/net/extradisks0/srv/nfs/guneshwors-extra-data/pypi_diff/pypi_decontaminated2_with_metadata_formatted.jsonl"
    n_samples = 20000
    seed = 42

    try:
        print(f"Loading local dataset from {data_files}.")
        dataset_stream = read_jsonl(data_files)

        # Shuffling is not performed as it would require loading the whole dataset into memory.
        # This matches the previous state where .shuffle() was commented out.
        shuffled_stream = dataset_stream

        # Iterate through the stream and apply filters until we have n samples
        print(f"Collecting {n_samples} samples after applying filters...")
        filters = [filter_problem_statement, filter_patch, filter_patch_test]
        count = 0
        processed_count = 0
        base_name = os.path.splitext(os.path.basename(data_files))[0]
        output_file = f"{base_name}_mini-50-5-5.jsonl"
        with open(output_file, 'w') as f_out:
            for instance in shuffled_stream:
                processed_count += 1
                if all(f(instance) for f in filters):
                    try:
                        jsoninstance = json.dumps(instance, default=default_json_serializer)
                        f_out.write(f"{jsoninstance}\n")
                        count += 1
                    except Exception as json_e:
                        print(f"Error serializing instance: {json_e}")
                if count >= n_samples:
                    break

                # Update progress every 100 records
                if processed_count % 100 == 0:
                    print(f"\rProcessed: {processed_count}, Collected: {count}", end="")

        print() # Add a newline for clean exit from progress indicator
        print(f"Collected {count} instances.")
        print(f"Saved mini dataset to {output_file}")

    except Exception as e:
        print(f"An error occurred: {e}")

