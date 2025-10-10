import json
import os
import subprocess
import argparse
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
import threading
import time
from collections import defaultdict

# Thread-safe progress tracking
progress_lock = threading.Lock()
repo_locks = defaultdict(threading.Lock)  # Per-repo locks for thread safety

def run_command(command, cwd=None, check=True, timeout=600):
    """Run a shell command with timeout and return the result."""
    try:
        result = subprocess.run(
            command,
            shell=True,
            cwd=cwd,
            capture_output=True,
            text=True,
            check=check,
            timeout=timeout
        )
        return result
    except subprocess.CalledProcessError as e:
        return None
    except subprocess.TimeoutExpired as e:
        print(f"⏰ Command timed out: {command}")
        return None

def ensure_base_repo_cloned(repo, base_repos_dir, max_retries=3):
    """Ensure the base repository is cloned. Returns the path to base repo or None if failed."""
    # Use repo name as directory (replace / with __)
    safe_repo_name = repo.replace("/", "__")
    base_repo_dir = Path(base_repos_dir) / safe_repo_name

    # Thread-safe per-repo operations
    with repo_locks[repo]:
        # If already exists and is a valid git repo, return it
        if base_repo_dir.exists() and (base_repo_dir / ".git").exists():
            return str(base_repo_dir)

        print(f"🔽 Cloning base repository: {repo}")

        for attempt in range(max_retries):
            try:
                # Clean up any partial clone
                if base_repo_dir.exists():
                    run_command(f"rm -rf {base_repo_dir}")

                # Create parent directory
                base_repo_dir.parent.mkdir(parents=True, exist_ok=True)

                # Clone the full repository to base location
                clone_url = f"https://github.com/{repo}.git"
                clone_cmd = f"git clone {clone_url} {base_repo_dir}"
                result = run_command(clone_cmd, timeout=300)

                if result is not None:
                    print(f"   ✅ Base repository cloned: {repo}")
                    return str(base_repo_dir)

                if attempt < max_retries - 1:
                    time.sleep(2 ** attempt)

            except Exception as e:
                print(f"   ❌ Attempt {attempt + 1} failed for base repo {repo}: {e}")
                if base_repo_dir.exists():
                    run_command(f"rm -rf {base_repo_dir}")
                if attempt < max_retries - 1:
                    time.sleep(2 ** attempt)

        return None

def create_instance_from_base(entry, base_repo_path, output_dir, progress_counter):
    """Create an instance directory by copying from base repo and checking out specific commit."""
    repo = entry["repo"]
    base_commit = entry["base_commit"]
    instance_id = entry["instance_id"]

    instance_dir = Path(output_dir) / instance_id

    with progress_lock:
        progress_counter[0] += 1
        current = progress_counter[0]
        print(f"[{current}] Creating instance {instance_id} from {repo}")

    # Skip if directory already exists and has the right commit
    if instance_dir.exists():
        try:
            result = run_command(f"git rev-parse HEAD", cwd=instance_dir)
            if result and result.stdout.strip() == base_commit:
                # Check if dataset_row.json exists, create if missing
                dataset_file = instance_dir / "dataset_row.json"
                if not dataset_file.exists():
                    try:
                        with open(dataset_file, 'w', encoding='utf-8') as f:
                            json.dump(entry, f, indent=2, ensure_ascii=False)
                        print(f"   💾 Added missing dataset_row.json")
                    except Exception as e:
                        print(f"   ⚠️  Failed to save dataset_row.json: {e}")

                print(f"   ✅ Already at correct commit {base_commit}")
                return {"success": True, "repo": repo, "instance_id": instance_id, "message": "Already exists"}
        except:
            pass

        print(f"   🧹 Cleaning existing directory...")
        run_command(f"rm -rf {instance_dir}")

    try:
        # Create parent directory
        instance_dir.parent.mkdir(parents=True, exist_ok=True)

        # Copy base repository (much faster than cloning)
        copy_cmd = f"cp -r {base_repo_path} {instance_dir}"
        result = run_command(copy_cmd, timeout=600)

        if result is None:
            return {"success": False, "repo": repo, "instance_id": instance_id, "error": "Failed to copy base repo"}

        # Checkout to the specific commit
        checkout_cmd = f"git checkout {base_commit}"
        result = run_command(checkout_cmd, cwd=instance_dir)

        if result is None:
            return {"success": False, "repo": repo, "instance_id": instance_id, "error": f"Failed to checkout {base_commit}"}

        # Save the full dataset entry as dataset_row.json
        dataset_file = instance_dir / "dataset_row.json"
        try:
            with open(dataset_file, 'w', encoding='utf-8') as f:
                json.dump(entry, f, indent=2, ensure_ascii=False)

        except Exception as e:
            print(f"   ⚠️  Failed to save dataset_row.json: {e}")

        print(f"   ✅ Instance created: {instance_id}")
        return {"success": True, "repo": repo, "instance_id": instance_id, "commit": base_commit}

    except Exception as e:
        print(f"   ❌ Error creating instance {instance_id}: {e}")
        if instance_dir.exists():
            run_command(f"rm -rf {instance_dir}")
        return {"success": False, "repo": repo, "instance_id": instance_id, "error": str(e)}

def create_instance_with_worktree(entry, base_repo_path, output_dir, progress_counter):
    """Create instance using git worktree (fastest for git repos)."""
    repo = entry["repo"]
    base_commit = entry["base_commit"]
    instance_id = entry["instance_id"]

    instance_dir = Path(output_dir) / instance_id

    with progress_lock:
        progress_counter[0] += 1
        current = progress_counter[0]
        print(f"[{current}] Creating instance {instance_id} from {repo}")

    try:
        # Remove existing worktree if present
        if instance_dir.exists():
            # Try to remove worktree first (might not be registered)
            run_command(f"git worktree remove --force {instance_dir}", cwd=base_repo_path)
            run_command(f"rm -rf {instance_dir}")

        # Ensure parent directory exists
        instance_dir.parent.mkdir(parents=True, exist_ok=True)

        # Create worktree at specific commit with longer timeout
        worktree_cmd = f"git worktree add {instance_dir.absolute()} {base_commit}"
        result = run_command(worktree_cmd, cwd=base_repo_path, timeout=600)
        if result is not None:
            # Verify the directory was created and we're at the right commit
            if instance_dir.exists():
                # Verify we're at the right commit
                check_result = run_command(f"git rev-parse HEAD", cwd=instance_dir)
                if check_result and check_result.stdout.strip() == base_commit:
                    # Save the full dataset entry as dataset_row.json
                    dataset_file = instance_dir / "dataset_row.json"
                    try:
                        with open(dataset_file, 'w', encoding='utf-8') as f:
                            json.dump(entry, f, indent=2, ensure_ascii=False)

                    except Exception as e:
                        print(f"   ⚠️  Failed to save dataset_row.json: {e}")

                    return {"success": True, "repo": repo, "instance_id": instance_id, "commit": base_commit}
                else:
                    print(f"   ⚠️  Worktree created but wrong commit, cleaning up...")
                    run_command(f"git worktree remove --force {instance_dir}", cwd=base_repo_path)
                    run_command(f"rm -rf {instance_dir}")
            else:
                print(f"   ⚠️  Worktree command succeeded but directory not created")

        # If worktree failed, fallback to copy method
        print(f"   🔄 Worktree failed, falling back to copy method...")
        return create_instance_from_base(entry, base_repo_path, output_dir, progress_counter)

    except Exception as e:
        print(f"   ⚠️  Worktree exception: {e}, falling back to copy method...")
        # Clean up any partial creation
        if instance_dir.exists():
            run_command(f"git worktree remove --force {instance_dir}", cwd=base_repo_path)
            run_command(f"rm -rf {instance_dir}")
        # Fallback to copy method
        return create_instance_from_base(entry, base_repo_path, output_dir, progress_counter)

def create_instance_for_docker(entry, base_repo_path, output_dir, progress_counter):
    """Create a self-contained repository copy suitable for Docker builds."""
    repo = entry["repo"]
    base_commit = entry["base_commit"]
    instance_id = entry["instance_id"]

    instance_dir = Path(output_dir) / instance_id

    with progress_lock:
        progress_counter[0] += 1
        current = progress_counter[0]
        print(f"[{current}] Creating Docker-ready instance {instance_id} from {repo}")

    try:
        # Clean existing directory
        if instance_dir.exists():
            run_command(f"rm -rf {instance_dir}")

        # Create parent directory
        instance_dir.parent.mkdir(parents=True, exist_ok=True)

        # Use rsync with optimizations for git repositories
        # -a: archive mode (preserves permissions, timestamps, etc.)
        # -H: preserve hard links (important for git packed objects)
        # -x: don't cross filesystem boundaries
        # --exclude='.git/logs': skip git logs (can be regenerated)
        rsync_cmd = f"rsync -aHx --exclude='.git/logs' {base_repo_path}/ {instance_dir}/"
        result = run_command(rsync_cmd, timeout=600)

        if result is None:
            # Fallback to cp if rsync fails or isn't available
            print(f"   ⚠️  rsync failed, falling back to cp...")
            copy_cmd = f"cp -r {base_repo_path} {instance_dir}"
            result = run_command(copy_cmd, timeout=600)

            if result is None:
                return {"success": False, "repo": repo, "instance_id": instance_id, "error": "Failed to copy base repo"}

        # Checkout to specific commit in the copy
        checkout_cmd = f"git checkout {base_commit}"
        result = run_command(checkout_cmd, cwd=instance_dir)

        if result is None:
            return {"success": False, "repo": repo, "instance_id": instance_id, "error": f"Failed to checkout {base_commit}"}

        # Save dataset info
        dataset_file = instance_dir / "dataset_row.json"
        try:
            with open(dataset_file, 'w', encoding='utf-8') as f:
                json.dump(entry, f, indent=2, ensure_ascii=False)
        except Exception as e:
            print(f"   ⚠️  Failed to save dataset_row.json: {e}")

        print(f"   ✅ Docker-ready instance created: {instance_id}")
        return {"success": True, "repo": repo, "instance_id": instance_id, "commit": base_commit}

    except Exception as e:
        print(f"   ❌ Error creating instance {instance_id}: {e}")
        if instance_dir.exists():
            run_command(f"rm -rf {instance_dir}")
        return {"success": False, "repo": repo, "instance_id": instance_id, "error": str(e)}

def group_entries_by_repo(entries):
    """Group entries by repository for optimized processing."""
    repo_groups = defaultdict(list)

    for entry in entries:
        repo_groups[entry["repo"]].append(entry)

    # Sort by number of instances (process repos with more instances first)
    sorted_repos = sorted(repo_groups.items(), key=lambda x: len(x[1]), reverse=True)

    print(f"📊 Repository distribution:")
    for repo, instances in sorted_repos[:10]:  # Show top 10
        print(f"   {repo}: {len(instances)} instances")
    if len(sorted_repos) > 10:
        print(f"   ... and {len(sorted_repos) - 10} more repositories")

    return sorted_repos

def process_repo_group(repo, instances, base_repos_dir, output_dir, progress_counter, max_workers_per_repo=3):
    """Process all instances for a single repository."""
    print(f"\n🔄 Processing repository: {repo} ({len(instances)} instances)")

    # Ensure base repository is cloned
    base_repo_path = ensure_base_repo_cloned(repo, base_repos_dir)
    if base_repo_path is None:
        # If base clone failed, mark all instances as failed
        return (0, len(instances), [
            {"repo": repo, "instance_id": inst["instance_id"], "error": "Base repository clone failed"}
            for inst in instances
        ])

    # Process instances for this repository
    successful = 0
    failed = 0
    failed_instances = []

    # Use fewer workers per repo to avoid overwhelming the system
    workers = min(max_workers_per_repo, len(instances))

    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {
            executor.submit(create_instance_for_docker, instance, base_repo_path, output_dir, progress_counter): instance
            for instance in instances
        }

        for future in as_completed(futures):
            instance = futures[future]
            try:
                result = future.result()
                if result["success"]:
                    successful += 1
                else:
                    failed += 1
                    failed_instances.append({
                        "repo": result["repo"],
                        "instance_id": result["instance_id"],
                        "error": result.get("error", "Unknown error")
                    })
            except Exception as e:
                failed += 1
                failed_instances.append({
                    "repo": instance["repo"],
                    "instance_id": instance["instance_id"],
                    "error": f"Exception: {e}"
                })

    print(f"   ✅ {repo}: {successful} successful, {failed} failed")
    return successful, failed, failed_instances

def process_jsonl_optimized(input_file, output_dir, base_repos_dir, max_workers=3):
    """Process JSONL file with repository-aware optimization."""

    # Read and group all entries
    print("📋 Reading and grouping entries by repository...")
    entries = []

    with open(input_file, 'r') as f:
        for line_no, line in enumerate(f, 1):
            try:
                entry = json.loads(line.strip())

                if "repo" not in entry or "base_commit" not in entry or "instance_id" not in entry:
                    print(f"⚠️  Line {line_no}: Missing required fields")
                    continue

                entries.append(entry)

            except json.JSONDecodeError as e:
                print(f"⚠️  Line {line_no}: Invalid JSON - {e}")
                continue

    # Group by repository
    repo_groups = group_entries_by_repo(entries)

    # Process each repository group
    progress_counter = [0]
    total_successful = 0
    total_failed = 0
    all_failed_instances = []

    print(f"\n🚀 Processing {len(repo_groups)} repositories with {len(entries)} total instances...")

    for repo, instances in repo_groups:
        successful, failed, failed_instances = process_repo_group(
            repo, instances, base_repos_dir, output_dir, progress_counter, max_workers
        )

        total_successful += successful
        total_failed += failed
        all_failed_instances.extend(failed_instances)

    return total_successful, total_failed, all_failed_instances

def main():
    parser = argparse.ArgumentParser(description="Optimized repository cloning with base repo reuse")
    parser.add_argument("--input_file", required=True, help="Input JSONL file path")
    parser.add_argument("--output_dir", required=True, help="Output directory for instance repositories")
    parser.add_argument("--base_repos_dir", required=True, help="Directory for base repository clones")
    parser.add_argument("--max_workers", type=int, default=3, help="Maximum concurrent repos to process")
    parser.add_argument("--dry_run", action="store_true", help="Show what would be done")

    args = parser.parse_args()

    if args.dry_run:
        print("🔍 DRY RUN - Analyzing file...")
        entries = []
        with open(args.input_file, 'r') as f:
            for line in f:
                try:
                    entry = json.loads(line.strip())
                    if "repo" in entry and "base_commit" in entry and "instance_id" in entry:
                        entries.append(entry)
                except:
                    pass

        repo_groups = group_entries_by_repo(entries)
        print(f"\n📊 Would process {len(entries)} instances from {len(repo_groups)} repositories")
        return

    # Create directories
    Path(args.output_dir).mkdir(parents=True, exist_ok=True)
    Path(args.base_repos_dir).mkdir(parents=True, exist_ok=True)

    # Process with optimization
    successful, failed, failed_instances = process_jsonl_optimized(
        args.input_file, args.output_dir, args.base_repos_dir, args.max_workers
    )

    # Summary
    print(f"\n🎉 Completed!")
    print(f"✅ Successful: {successful}")
    print(f"❌ Failed: {failed}")

    if failed_instances:
        failed_file = Path(args.output_dir) / "failed_instances.json"
        with open(failed_file, 'w') as f:
            json.dump(failed_instances, f, indent=2)
        print(f"💾 Saved {len(failed_instances)} failed instances to: {failed_file}")

if __name__ == "__main__":
    main()