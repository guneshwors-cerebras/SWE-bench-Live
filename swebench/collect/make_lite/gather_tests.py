import argparse
import json
import os
import re
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from unidiff import PatchSet


def find_dockerfile(instance_dir, dockerfile='Dockerfile.1'):
    """
    Finds the Dockerfile for a given instance_id in the dockerfile_dir.
    """
    dockerfile_path = os.path.join(instance_dir, dockerfile)
    if os.path.exists(dockerfile_path):
        return dockerfile_path

    return None


def get_changed_files_from_patch(patch_text):
    """
    Parses a unidiff patch and returns a list of changed file paths.
    """
    if not patch_text:
        return []
    patch = PatchSet(patch_text)
    return [f.path for f in patch if f.path.endswith('.py')]


def run_tests_and_get_report(docker_image_tag, files_to_check):
    """
    Runs pytest inside a docker container, generates a JUnit XML report,
    and returns the path to the report file.
    """
    if not files_to_check:
        return None

    try:
        # Create a temporary directory to store the report
        tmpdir = tempfile.mkdtemp()
        report_filename = "junit_report.xml"
        host_report_path = os.path.join(tmpdir, report_filename)
        container_report_path = f"/tmp/{report_filename}"

        command = [
            "docker", "run", "--rm",
            "-v", f"{tmpdir}:/tmp",
            docker_image_tag,
            "pytest", "-o", "junit_family='xunit1'", f"--junitxml={container_report_path}"
        ] + files_to_check

        print(f"  Running command: {' '.join(command)}")

        # We don't check for success because we want the report even if tests fail
        subprocess.run(
            command,
            capture_output=True,
            text=True,
        )

        if os.path.exists(host_report_path):
            return host_report_path
        else:
            # Cleanup if report was not created
            os.rmdir(tmpdir)
            return None
    except Exception as e:
        print(f"  Error running pytest for {docker_image_tag}: {e}")
        # Ensure cleanup happens on error too
        if 'tmpdir' in locals() and os.path.exists(tmpdir):
            os.rmdir(tmpdir)
        return None

def apply_patch_and_run_tests(docker_image_tag, patch, test_patch, files_to_check):
    """
    Applies a test patch inside a docker container and runs pytest to get a JUnit XML report.
    """
    if not patch or not test_patch:
        return None, None

    if not files_to_check:
        return None, None

    try:
        # Create a temporary directory to store the patch and report
        tmpdir = tempfile.mkdtemp()
        testpatch_file_path = os.path.join(tmpdir, "test_patch.diff")
        patch_file_path = os.path.join(tmpdir, "patch.diff")
        report_filename_test_patch = "junit_report_after_test_patch.xml"
        report_filename_patch = "junit_report_after_patch.xml"
        host_report_path_test_patch = os.path.join(tmpdir, report_filename_test_patch)
        host_report_path_patch = os.path.join(tmpdir, report_filename_patch)
        container_report_path_test_patch = f"/tmp/{report_filename_test_patch}"
        container_report_path_patch = f"/tmp/{report_filename_patch}"

        # Write the patch to a file
        with open(testpatch_file_path, 'w') as f:
            f.write(test_patch)

        with open(patch_file_path, 'w') as f:
            f.write(patch)

        command_test_patch = [
            "docker", "run", "--rm",
            "-v", f"{tmpdir}:/tmp",
            docker_image_tag,
            "bash", "-c",
            f"cd /app && git apply /tmp/test_patch.diff && pytest -o junit_family='xunit1' --junitxml={container_report_path_test_patch} {' '.join(files_to_check)}"
        ]

        command_patch = [
            "docker", "run", "--rm",
            "-v", f"{tmpdir}:/tmp",
            docker_image_tag,
            "bash", "-c",
            f"cd /app && git apply /tmp/test_patch.diff && git apply /tmp/patch.diff && pytest -o junit_family='xunit1' --junitxml={container_report_path_patch} {' '.join(files_to_check)}"
        ]

        # We don't check for success because we want the report even if tests fail
        subprocess.run(
            command_test_patch,
            capture_output=True,
            text=True,
        )

        subprocess.run(
            command_patch,
            capture_output=True,
            text=True,
        )

        if os.path.exists(host_report_path_test_patch) and os.path.exists(host_report_path_patch):
            return host_report_path_test_patch, host_report_path_patch
        else:
            # Cleanup if report was not created
            if os.path.exists(host_report_path_test_patch):
                os.remove(host_report_path_test_patch)
            if os.path.exists(host_report_path_patch):
                os.remove(host_report_path_patch)
            os.rmdir(tmpdir)
            return None, None
    except Exception as e:
        print(f"  Error applying patch and running pytest for {docker_image_tag}: {e}")
        # Ensure cleanup happens on error too
        if 'tmpdir' in locals() and os.path.exists(tmpdir):
            if os.path.exists(host_report_path_test_patch):
                os.remove(host_report_path_test_patch)
            if os.path.exists(host_report_path_patch):
                os.remove(host_report_path_patch)
            os.rmdir(tmpdir)
        return None, None

def parse_junit_xml_report(report_path):
    """
    Parses a JUnit XML report and returns lists of passed and failed tests.
    """
    passed_tests = []
    failed_tests = []

    if not report_path or not os.path.exists(report_path):
        return passed_tests, failed_tests

    try:
        tree = ET.parse(report_path)
        root = tree.getroot()

        for testcase in root.findall('.//testcase'):
            # Use file and name attributes for pytest-style test node IDs
            test_file = testcase.get('file')
            classname = testcase.get('classname')
            test_name_part = testcase.get('name')

            if test_file and classname:
                # For class-based tests: file::ClassName.method_name
                class_part = classname.split('.')[-1]  # Get just the class name
                test_name = f"{test_file}::{class_part}.{test_name_part}"
            elif test_file:
                # For function-based tests: file::function_name
                test_name = f"{test_file}::{test_name_part}"
            else:
                # Skip tests without file or classname information
                print(f"  Warning: Skipping test without file or classname info: {test_name_part}")
                continue

            if testcase.find('failure') is not None:
                failure_message = testcase.find('failure').get('message')
                failed_tests.append(f"{test_name} - {failure_message}")
            else:
                passed_tests.append(test_name)
    except ET.ParseError as e:
        print(f"  Error parsing JUnit XML report {report_path}: {e}")


    return passed_tests, failed_tests


def process_dataset(dataset_path):
    """
    Reads a JSONL dataset and yields the instance_id, patch, and test_patch for each record.
    """
    with open(dataset_path, 'r') as f:
        for line in f:
            data = json.loads(line)
            instance_id = data.get("instance_id")
            patch = data.get("patch")
            test_patch = data.get("test_patch")
            if instance_id and test_patch and patch:
                yield instance_id, patch, test_patch


def should_process_instance(instance_id):
    """
    Checks if an instance should be processed based on skip and white lists.
    """
    # If a whitelist is defined, only process instances in the whitelist.
    white_list = [
        # "some_instance_id_to_exclusively_process"

    ]
    if white_list and instance_id not in white_list:
        return False

    if instance_id.startswith("PrefectHQ__ControlFlow"):
        return True

    # If a skip list is defined, do not process instances in the skip list.
    skip_list = [
        "hpcaitech__ColossalAI-2444",
        "hpcaitech__ColossalAI-4479",
        "hpcaitech__ColossalAI-3987",
        "hpcaitech__ColossalAI-4080",
        "hpcaitech__ColossalAI-4471",
        "hpcaitech__ColossalAI-6059",
    ]
    if instance_id in skip_list:
        return False

    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Gather tests for a given dataset by finding corresponding Dockerfiles.")
    parser.add_argument(
        "--input_dataset",
        type=str,
        required=True,
        help="Path to the input dataset file (e.g., a .jsonl file)."
    )
    parser.add_argument(
        "--dockerfile_dir",
        type=str,
        required=True,
        help="Directory to search for corresponding Dockerfiles."
    )
    parser.add_argument(
        "--work_dir",
        type=str,
        default=None,
        help="Optional directory to copy dockerfile contexts to before building."
    )
    parser.add_argument(
        "--no_cache",
        action="store_true",
        help="Build docker images without cache."
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Limit the number of instances to process."
    )

    args = parser.parse_args()

    print(f"Input dataset: {args.input_dataset}")
    print(f"Dockerfile directory: {args.dockerfile_dir}")
    if args.work_dir:
        print(f"Working directory: {args.work_dir}")

    count = 0
    for instance_id, patch, test_patch in process_dataset(args.input_dataset):
        if args.limit and count >= args.limit:
            break

        if not should_process_instance(instance_id):
            print(f"  Skipping instance ID: {instance_id}")
            count += 1
            continue

        changed_files = get_changed_files_from_patch(test_patch)
        print(f"Instance ID: {instance_id}")
        print(f"  Changed test files: {changed_files}")

        build_context_dir = os.path.join(args.dockerfile_dir, instance_id)

        if args.work_dir:
            # Check if output files already exist
            output_dir = os.path.join(args.work_dir, instance_id)
            p2p_path = os.path.join(output_dir, 'p2p_tests.json')
            f2p_path = os.path.join(output_dir, 'f2p_tests.json')

            if os.path.exists(p2p_path) and os.path.exists(f2p_path):
                print(f"  Skipping {instance_id} - output files already exist")
                count += 1
                continue

            print(f"  Copying {build_context_dir} to {args.work_dir}")
            # Ensure the base of the destination exists
            os.makedirs(args.work_dir, exist_ok=True)
            rsync_command = ["rsync", "-a", "--exclude", "*_docker_image.tar", f"{build_context_dir}/", os.path.join(args.work_dir, instance_id)]
            subprocess.run(rsync_command, check=True)
            build_context_dir = os.path.join(args.work_dir, instance_id)

        dockerfile_path = find_dockerfile(build_context_dir)
        if dockerfile_path:
            docker_image_tag = f"{instance_id.lower()}"

            # To build, one would run:
            docker_build_command = ["docker", "build", "--quiet", "-t", docker_image_tag, "-f", f"{build_context_dir}/Dockerfile.1", build_context_dir]
            if args.no_cache:
                docker_build_command.append("--no-cache")

            print(f"  Building docker image: {' '.join(docker_build_command)}")
            subprocess.run(docker_build_command, check=True)

            # Step 1: Run tests at base commit and get report
            report_path = run_tests_and_get_report(docker_image_tag, changed_files)
            passed_base, failed_base = [], []
            if report_path:
                passed_base, failed_base = parse_junit_xml_report(report_path)
                print(f"  Passed tests: {len(passed_base)}")
                print(f"  Failed tests: {len(failed_base)}")
                # if failed_base:
                #     for f in failed_base:
                #         print(f"    {f}")
            else:
                print("  Could not generate or find test report.")

            # Step 2: Apply test patch and rerun tests and get report
            report_path_after_test_patch, report_path_after_patch = apply_patch_and_run_tests(docker_image_tag, patch, test_patch, changed_files)
            passed_test_patch, failed_test_patch = [], []
            if report_path_after_test_patch:
                passed_test_patch, failed_test_patch = parse_junit_xml_report(report_path_after_test_patch)
                print(f"  Passed tests after test patch: {len(passed_test_patch)}")
                print(f"  Failed tests after test patch: {len(failed_test_patch)}")
                # if failed_test_patch:
                #     for f in failed_test_patch:
                #         print(f"    {f}")
            else:
                print("  Could not generate or find test report after test patch.")

            passed_patch, failed_patch = [], []
            if report_path_after_patch:
                passed_patch, failed_patch = parse_junit_xml_report(report_path_after_patch)
                print(f"  Passed tests after patch: {len(passed_patch)}")
                print(f"  Failed tests after patch: {len(failed_patch)}")
                # if failed_patch:
                #     for f in failed_patch:
                #         print(f"    {f}")
            else:
                print("  Could not generate or find test report after patch.")

            # Step 3: Gather P2P and F2P tests
            p2p_tests = set(passed_base) & set(passed_test_patch) & set(passed_patch)
            print(f"  p2p_tests (passed in all 3 runs): {len(p2p_tests)}")
            for test in sorted(list(p2p_tests)):
                print(f"    {test}")

            failed_test_patch_names = {t.split(' - ')[0] for t in failed_test_patch}
            f2p_tests = failed_test_patch_names & set(passed_patch)
            print(f"  f2p_tests (failed after test patch, passed after patch): {len(f2p_tests)}")
            for test in sorted(list(f2p_tests)):
                print(f"    {test}")

            if args.work_dir:
                output_dir = os.path.join(args.work_dir, instance_id)
                os.makedirs(output_dir, exist_ok=True)

                p2p_path = os.path.join(output_dir, 'p2p_tests.json')
                print(f"  Writing {len(p2p_tests)} p2p tests to {p2p_path}")
                with open(p2p_path, 'w') as f:
                    json.dump(sorted(list(p2p_tests)), f, indent=4)

                f2p_path = os.path.join(output_dir, 'f2p_tests.json')
                print(f"  Writing {len(f2p_tests)} f2p tests to {f2p_path}")
                with open(f2p_path, 'w') as f:
                    json.dump(sorted(list(f2p_tests)), f, indent=4)

        else:
            print(f"  Dockerfile not found for {instance_id}")
        count += 1
