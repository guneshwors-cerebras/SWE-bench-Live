import csv
import json
import asyncio
import aiohttp
from rich.console import Console
from rich.progress import BarColumn, Progress, TextColumn
import fire
from typing import List, Dict, Any

# Import common functions from crawl_pypi
from crawl_pypi import (
    load_tokens,
    normalize_github_repo,
    github_api_request_async,
    process_batch
)

async def fetch_single_repo_async(session: aiohttp.ClientSession, token_cycle, repo_info: Dict, semaphore: asyncio.Semaphore):
    """Fetch a single repository's data using GitHub API asynchronously."""
    async with semaphore:  # Limit concurrent requests
        url = f"https://api.github.com/repos/{repo_info['owner']}/{repo_info['repo_name']}"

        try:
            repo_data = await github_api_request_async(session, token_cycle, url)

            if repo_data:
                # Add CSV row data to metadata instead of PyPI package
                repo_data['csv_row_data'] = repo_info['csv_row']
                repo_data['csv_row_index'] = repo_info['row_index']
                repo_data['original_repo_url'] = repo_info['original_url']
                return {'success': True, 'data': repo_data, 'repo_info': repo_info}
            else:
                return {
                    'success': False,
                    'repo_info': repo_info,
                    'error': 'Repository not found'
                }
        except Exception as e:
            return {
                'success': False,
                'repo_info': repo_info,
                'error': str(e)
            }

async def crawl_github_repos_async(csv_file: str, repo_column: str = "github_repo",
                                  tokens_file: str = ".cache/tokens.txt",
                                  batch_size: int = 50, max_concurrent: int = 20):
    """
    Crawl GitHub repositories asynchronously with batching from a CSV file.

    Args:
        csv_file: Path to CSV file with GitHub repository URLs
        repo_column: Name of the column containing GitHub repository URLs (default: "github_repo")
        tokens_file: Path to the tokens file
        batch_size: Number of repos to process in each batch
        max_concurrent: Maximum concurrent requests
    """
    output_file = csv_file.replace('.csv', '_repos.jsonl')

    console = Console()
    token_cycle = load_tokens(tokens_file)

    # Read CSV file
    repos_to_fetch = []
    with open(csv_file, 'r', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        for i, row in enumerate(reader):
            github_repo = row.get(repo_column, '').strip()

            # Handle owner/repo format directly
            if '/' in github_repo:
                parts = github_repo.split('/')
                if len(parts) >= 2:
                    owner = parts[0]
                    repo_name = parts[1]
                else:
                    console.print(f"[yellow]Skipping invalid repo format:[/yellow] {github_repo}")
                    continue
            else:
                console.print(f"[yellow]Skipping invalid repo format:[/yellow] {github_repo}")
                continue

            if owner and repo_name:
                repos_to_fetch.append({
                    'row_index': i,
                    'owner': owner,
                    'repo_name': repo_name,
                    'original_url': github_repo,
                    'csv_row': row,
                    'package': github_repo,
                })
            else:
                console.print(f"[yellow]Skipping invalid repo format:[/yellow] {github_repo}")

    console.print(f"[cyan]Found {len(repos_to_fetch)} valid repositories to fetch[/cyan]")
    console.print(f"[cyan]Processing in batches of {batch_size} with max {max_concurrent} concurrent requests[/cyan]")
    console.print(f"[cyan]Output will be saved to:[/cyan] {output_file}")

    # Create semaphore to limit concurrent requests
    semaphore = asyncio.Semaphore(max_concurrent)

    successful_count = 0
    failed_repos = []

    # Setup progress tracking
    progress = Progress(
        "[progress.description]{task.description}",
        BarColumn(),
        TextColumn("Processed [bold blue]{task.completed}[/bold blue] / [bold blue]{task.total}[/bold blue] batches"),
        console=console,
    )

    # Calculate total batches
    total_batches = (len(repos_to_fetch) + batch_size - 1) // batch_size

    async with aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=30),
        connector=aiohttp.TCPConnector(limit=max_concurrent * 2)
    ) as session:

        with open(output_file, "w", encoding="utf-8") as output_f, progress:
            task_id = progress.add_task("Processing batches...", total=total_batches)

            # Process in batches
            for i in range(0, len(repos_to_fetch), batch_size):
                batch = repos_to_fetch[i:i + batch_size]
                batch_num = i // batch_size + 1

                # Process current batch
                batch_results = await process_batch(session, token_cycle, batch, semaphore)

                # Write results immediately (streaming)
                for result in batch_results:
                    if result['success']:
                        repo_data = result['data']

                        json.dump(repo_data, output_f)
                        output_f.write("\n")
                        output_f.flush()

                        successful_count += 1
                        progress.log(f"[green]✓[/green] Row {result['repo_info']['row_index']} -> {repo_data['full_name']} ({repo_data['stargazers_count']} stars)")
                    else:
                        failed_repos.append({
                            'row_index': result['repo_info']['row_index'],
                            'repo_url': result['repo_info']['original_url'],
                            'error': result['error'],
                            'csv_row_data': result['repo_info']['csv_row']
                        })

                progress.update(task_id, advance=1)

                # Small delay between batches to be respectful to GitHub
                if i + batch_size < len(repos_to_fetch):
                    await asyncio.sleep(0.1)

    # Write failed repos to separate file for debugging
    if failed_repos:
        failed_file = output_file.replace('.jsonl', '_failed.json')
        with open(failed_file, "w", encoding="utf-8") as f:
            json.dump(failed_repos, f, indent=2)
        console.print(f"[yellow]Failed repos saved to:[/yellow] {failed_file}")

    console.print(f"\n[bold green]Done.[/bold green]")
    console.print(f"Successfully fetched: [bright_white]{successful_count}[/bright_white] repos")
    console.print(f"Failed: [bright_white]{len(failed_repos)}[/bright_white] repos")
    console.print(f"Saved to: [italic]{output_file}[/italic]")

def crawl_github_repos(csv_file: str, repo_column: str = "github_repo",
                      tokens_file: str = ".cache/tokens.txt",
                      batch_size: int = 50, max_concurrent: int = 20):
    """
    Synchronous wrapper for the async crawl function.

    Args:
        csv_file: Path to CSV file with GitHub repository URLs
        repo_column: Name of the column containing GitHub repository URLs (default: "github_repo")
        tokens_file: Path to the tokens file (default: ".cache/tokens.txt")
        batch_size: Number of repos to process in each batch (default: 50)
        max_concurrent: Maximum concurrent requests (default: 20)
    """
    asyncio.run(crawl_github_repos_async(csv_file, repo_column, tokens_file, batch_size, max_concurrent))

if __name__ == "__main__":
    # Expose main function via Fire CLI
    fire.Fire(crawl_github_repos)