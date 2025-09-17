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
)
from datasets import load_dataset, disable_caching, DatasetDict, IterableDatasetDict, Dataset
import itertools
import os

disable_caching()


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
        or not leq_n_files(patch_text, 1)
        or not leq_n_hunks(patch_text, 3)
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


def take_subset_streaming(dset, n, name="", seed=42):
    print(f"Taking subset of {n} instances", end="")
    if name:
        print(f" for {name}.")
    else:
        print(".")

    # For streaming datasets, we need to collect instances first
    dset = dset.shuffle(seed=seed)

    # Take first n instances
    instances = list(itertools.islice(dset, n))
    print(f"Sampled {len(instances)} instances.")

    return instances


if __name__ == "__main__":
    # Load the local dataset in streaming mode
    data_files = "/net/extradisks0/srv/nfs/guneshwors-extra-data/github_diff/raw_tasks_with_metadata_restructured.jsonl"  # Update this path

    try:
        print(f"Loading local dataset from {data_files} in streaming mode...")
        dataset_stream = load_dataset('json', data_files=data_files, streaming=True)

        # If it's a DatasetDict, get the main split
        if isinstance(dataset_stream, IterableDatasetDict):
            # Get the first available split (usually 'train')
            split_name = list(dataset_stream.keys())[0]
            dataset_stream = dataset_stream[split_name]
            print(f"Using split: {split_name}")

        print("Loaded dataset in streaming mode.")

        # Apply filters to streaming dataset
        filtered_stream = apply_filters_streaming(
            dataset_stream,
            [filter_problem_statement, filter_patch, filter_patch_test],
            "dataset"
        )

        subset = take_subset_streaming(filtered_stream, 1000, "total", seed=42)

        # Save as JSONL
        dataset = Dataset.from_list(subset)
        base_name = os.path.splitext(os.path.basename(data_files))[0]
        output_file = f"{base_name}_lite.jsonl"
        dataset.to_json(output_file)

        print(f"Saved lite dataset to {output_file}")

    except Exception as e:
        print(f"Error loading local dataset: {e}")

