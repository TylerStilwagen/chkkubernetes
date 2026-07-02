To run or enforce GitHub Actions across all repositories in a GitHub organization, you must use either GitHub Repository Rulesets, Reusable Workflows, or a Matrix Orchestration Workflow.

The best method depends on whether you want to centrally enforce a mandatory workflow, share common step logic, or dynamically trigger a script across all projects.

1. Enforce Code Standards Globally (Repository Rulesets) 
If your goal is to force all organization repositories to run specific compliance, linting, or security builds before merging code, use GitHub's native Repository Rulesets. 

• How it works: You define a workflow in a central repository, then create an organization-level rule that prevents pull requests from being merged until that workflow passes. 

• Setup steps: 

	1. Store your shared workflow file inside a centralized repository (e.g., ). 
	2. Navigate to your organization Settings &gt; Repository &gt; Rulesets. 
	3. Create a new ruleset and target All repositories (or select a subset by pattern/topic). 
	4. Under Protected branches, enable Require status checks to pass before merging. 
	5. Add your centralized workflow as a required status check.

2. Share Standard Logic (Reusable Workflows) 
If you want to provide a standard pipeline that individual teams can easily opt into, use a centralized Reusable Workflow. 

• How it works: You maintain the core workflow code in one central location. Other repositories reference it with a single line of code. 

• Central Workflow (.github/workflows/shared.yml): 

```yaml
name: Shared CI
on:
  workflow_call: # Required to make it reusable
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: echo "Running centralized corporate build pipeline..."
```


• Caller Workflow (In any other repo): 

```yaml
on: [push]
jobs:
  run-shared-logic:
    uses: your-org-name/central-repo/.github/workflows/shared.yml@main

```

• Note: Ensure you grant visibility access. Go to the central repository's Settings > Actions > General and change Access to Accessible from repositories in the organization.

3. Loop and Automate (Dynamic Matrix Workflow) 
If you need to push a change, run a script, or update a file across every single repository dynamically, you can use a matrix workflow that calls the GitHub API. 

• How it works: A single "orchestrator" workflow uses an action like Get Organization Repository Names to fetch all repositories. It then pipes that list into a GitHub Actions strategy matrix to execute jobs in parallel.

```yaml
name: Run Across All Repos
on: workflow_dispatch

jobs:
  get-repositories:
    runs-on: ubuntu-latest
    outputs:
      repo-matrix: ${{ steps.fetch-repos.outputs.repos }}
    steps:
      - id: fetch-repos
        uses: austenstone/get-org-repos@main
        with:
          github-token: ${{ secrets.ORG_LEVEL_ADMIN_TOKEN }}

  execute-task:
    needs: get-repositories
    runs-on: ubuntu-latest
    strategy:
      matrix:
        repo: ${{ fromJson(needs.get-repositories.outputs.repo-matrix) }}
      fail-fast: false
    steps:
      - name: Checkout Target Repo
        uses: actions/checkout@v4
        with:
          repository: ${{ github.repository_owner }}/${{ matrix.repo }}
          token: ${{ secrets.ORG_LEVEL_ADMIN_TOKEN }}
      - name: Perform Task
        run: |
          echo "Automating tasks inside repository: ${{ matrix.repo }}"

```

GitHub Actions limits a single workflow run to a maximum of 256 matrix jobs. If your organization has more than 256 repositories, you will need to process them sequentially inside a standard bash loop using the GitHub CLI () rather than relying on a matrix strategy.