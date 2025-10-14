import docker
import os
from pathlib import Path

from argparse import ArgumentParser

from swebench.harness.constants import KEY_INSTANCE_ID
from swebench.harness.docker_build import build_instance_images
from swebench.harness.docker_utils import list_images
from swebench.harness.test_spec.test_spec import make_test_spec
from swebench.harness.utils import load_swebench_dataset, str2bool

def get_image_tar_dir():
    """Get the directory for storing Docker image tar files from environment variable."""
    tar_dir = os.environ.get('DOCKER_IMAGE_TAR_DIR')
    if tar_dir:
        tar_path = Path(tar_dir)
        tar_path.mkdir(parents=True, exist_ok=True)
        return tar_path
    return None

def check_image_exists_local_or_tar(client: docker.DockerClient, image_name: str):
    """Check if image exists locally or as tar file."""
    # Check if image exists in Docker
    try:
        client.images.get(image_name)
        return True
    except docker.errors.ImageNotFound:
        pass

    # Check if tar file exists
    tar_dir = get_image_tar_dir()
    if tar_dir:
        safe_name = image_name.replace(":", "_").replace("/", "_")
        tar_file = tar_dir / f"{safe_name}.tar"
        return tar_file.exists()

    return False

def filter_dataset_to_build(
    dataset: list,
    instance_ids: list | None,
    client: docker.DockerClient,
    force_rebuild: bool,
    namespace: str = None,
    tag: str = None,
):
    """
    Filter the dataset to only include instances that need to be built.
    Now checks both local Docker storage and tar files.

    Args:
        dataset (list): List of instances (usually all of SWE-bench dev/test split)
        instance_ids (list): List of instance IDs to build.
        client (docker.DockerClient): Docker client.
        force_rebuild (bool): Whether to force rebuild all images.
    """
    # Get existing images from Docker
    existing_images = list_images(client)
    data_to_build = []

    if instance_ids is None:
        instance_ids = [instance[KEY_INSTANCE_ID] for instance in dataset]

    # Check if all instance IDs are in the dataset
    not_in_dataset = set(instance_ids).difference(
        set([instance[KEY_INSTANCE_ID] for instance in dataset])
    )
    if not_in_dataset:
        raise ValueError(f"Instance IDs not found in dataset: {not_in_dataset}")

    # Show tar directory status
    tar_dir = get_image_tar_dir()
    if tar_dir:
        print(f"Using Docker image tar storage: {tar_dir}")
    else:
        print("Docker image tar storage not configured (DOCKER_IMAGE_TAR_DIR not set)")

    for instance in dataset:
        if instance[KEY_INSTANCE_ID] not in instance_ids:
            # Skip instances not in the list
            continue

        # Check if the instance needs to be built (based on force_rebuild flag and existing images)
        spec = make_test_spec(instance, namespace=namespace, instance_image_tag=tag)

        if force_rebuild:
            data_to_build.append(instance)
        elif not check_image_exists_local_or_tar(client, spec.instance_image_key):
            data_to_build.append(instance)

    return data_to_build


def main(
    dataset_name,
    split,
    instance_ids,
    max_workers,
    force_rebuild,
    open_file_limit,
    namespace,
    tag,
):
    """
    Build Docker images for the specified instances.
    Automatically saves to tar if DOCKER_IMAGE_TAR_DIR is set.

    Args:
        instance_ids (list): List of instance IDs to build.
        max_workers (int): Number of workers for parallel processing.
        force_rebuild (bool): Whether to force rebuild all images.
        open_file_limit (int): Open file limit.
    """
    # Set open file limit
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_NOFILE, (open_file_limit, open_file_limit))
    except ImportError:
        print("`resource` not available on your system; skipping open file limit setting")

    client = docker.from_env(timeout=1200)

    # Show configuration
    tar_dir = get_image_tar_dir()
    if tar_dir:
        print(f"🗄️  Docker images will be saved to tar files in: {tar_dir}")
        # Show existing tar files count
        existing_tars = list(tar_dir.glob("*.tar"))
        print(f"Found {len(existing_tars)} existing image tar files")

    # Filter out instances that were not specified
    dataset = load_swebench_dataset(dataset_name, split)
    dataset = filter_dataset_to_build(
        dataset, instance_ids, client, force_rebuild, namespace, tag
    )

    if len(dataset) == 0:
        print("All images exist (locally or in tar). Nothing left to build.")
        return 0

    # Build images for remaining instances
    successful, failed = build_instance_images(
        client=client,
        dataset=dataset,
        force_rebuild=force_rebuild,
        max_workers=max_workers,
        namespace=namespace,
        tag=tag,
    )
    print(f"Successfully built {len(successful)} images")
    if failed:
        print(f"Failed to build {len(failed)} images:")
        for fail in failed[:10]:  # Show first 10 failures
            print(f"   - {fail}")
        if len(failed) > 10:
            print(f"   ... and {len(failed) - 10} more")

    # Show tar directory status after build
    if tar_dir:
        existing_tars = list(tar_dir.glob("*.tar"))
        print(f"Total image tar files: {len(existing_tars)}")

        # Calculate approximate storage used
        total_size = sum(f.stat().st_size for f in existing_tars)
        size_gb = total_size / (1024**3)
        print(f"Approximate tar storage used: {size_gb:.1f} GB")

    return len(failed)  # Return number of failures as exit code

if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument(
        "--dataset_name",
        type=str,
        default="SWE-bench/SWE-bench_Lite",
        help="Name of the dataset to use",
    )
    parser.add_argument("--split", type=str, default="test", help="Split to use")
    parser.add_argument(
        "--instance_ids",
        nargs="+",
        type=str,
        help="Instance IDs to run (space separated)",
    )
    parser.add_argument(
        "--max_workers", type=int, default=4, help="Max workers for parallel processing"
    )
    parser.add_argument(
        "--force_rebuild", type=str2bool, default=False, help="Force rebuild images"
    )
    parser.add_argument(
        "--open_file_limit", type=int, default=8192, help="Open file limit"
    )
    parser.add_argument(
        "--namespace", type=str, default=None, help="Namespace to use for the images"
    )
    parser.add_argument(
        "--tag", type=str, default=None, help="Tag to use for the images"
    )
    args = parser.parse_args()
    exit_code = main(**vars(args))
    exit(exit_code)
