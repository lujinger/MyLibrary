# Release script: feature/hotfix branch -> develop -> main -> tag -> align develop
# Usage (run from project root):
#   .\scripts\release.ps1 -FeatureBranch hotfix/xxx -Version v0.4.6
#
# Prerequisites: changes are already committed on -FeatureBranch, working tree clean.
# This script only does merge/push/tag; it does NOT git add (to avoid dirty files).

param(
    [Parameter(Mandatory = $true)]
    [string]$FeatureBranch,

    [Parameter(Mandatory = $true)]
    [string]$Version,

    [string]$MergeMessage = ""
)

$ErrorActionPreference = "Stop"

function Step {
    param([string]$Desc, [scriptblock]$Action)
    Write-Host "`n>>> $Desc" -ForegroundColor Cyan
    $prevEAP = $ErrorActionPreference
    $ErrorActionPreference = "Continue"   # 原生命令的 stderr 不触发中断，只看退出码
    & $Action
    $code = $LASTEXITCODE
    $ErrorActionPreference = $prevEAP
    if ($code -ne 0) {
        Write-Host "[FAIL] $Desc -- stopped, please investigate" -ForegroundColor Red
        exit 1
    }
}

function Ask-Continue {
    param([string]$Prompt)
    $answer = Read-Host "$Prompt [y/N]"
    if ($answer -ne "y" -and $answer -ne "Y") {
        Write-Host "Cancelled" -ForegroundColor Yellow
        exit 0
    }
}

# ---------- Pre-checks ----------
# 1. Working tree must be clean
$dirty = git status --porcelain
if ($dirty) {
    Write-Host "Working tree is dirty. Commit or stash first:" -ForegroundColor Red
    $dirty
    exit 1
}

# 2. Tag must not already exist
$exists = git tag --list $Version
if ($exists) {
    Write-Host "Tag $Version already exists! Do not rewrite a pushed tag." -ForegroundColor Red
    exit 1
}

# 3. Feature branch must exist
$branchExists = git branch --list $FeatureBranch
if (-not $branchExists) {
    Write-Host "Branch $FeatureBranch does not exist" -ForegroundColor Red
    exit 1
}

Write-Host "`n=== Release Plan ===" -ForegroundColor Yellow
Write-Host "  Feature branch : $FeatureBranch"
Write-Host "  Version        : $Version"
Write-Host "  Flow           : $FeatureBranch -> develop(test) -> push -> main -> tag -> align develop"
Ask-Continue "Confirm start release?"

# ---------- Release Step 1: feature -> develop + test + push ----------
Step "Checkout develop and pull latest" { git checkout develop; git pull origin develop }

if (-not $MergeMessage) {
    $MergeMessage = "merge: $FeatureBranch -> develop ($Version)"
}
Step "Merge $FeatureBranch into develop (--no-ff)" {
    git merge --no-ff $FeatureBranch -m $MergeMessage
}

Step "Run regression tests (summary only)" {
    $out = python manage.py test 2>&1
    $out | Select-String -Pattern "FAILED|ERROR|Ran [0-9]+ tests|OK"
}

Step "Push develop" { git push origin develop }
Write-Host "`n  [ACTION] Please verify CI is green on GitHub Actions before continuing" -ForegroundColor Magenta
Ask-Continue "Is CI all green?"

# ---------- Release Step 2: develop -> main + gate + tag ----------
Step "Checkout main and pull latest" { git checkout main; git pull origin main }
Step "Merge develop into main (--no-ff)" {
    git merge --no-ff develop -m "merge: develop -> main ($Version)"
}

# Gate: all develop commits must be in main
$behind = git rev-list --count main..develop
if ($behind -ne 0) {
    Write-Host "[GATE FAIL] develop is ahead of main by $behind commits" -ForegroundColor Red
    exit 1
}

Step "Create tag $Version" { git tag -a $Version -m "$Version" }
Step "Push main + tags" { git push origin main --tags }

# Gate: tag must be ancestor of main
git merge-base --is-ancestor $Version main
if ($LASTEXITCODE -ne 0) {
    Write-Host "[GATE FAIL] tag $Version is not on main" -ForegroundColor Red
    exit 1
}

# ---------- Release Step 3: align develop with main ----------
Step "Back to develop and align with main" {
    git checkout develop
    git merge main
}
Step "Push develop" { git push origin develop }

# ---------- Release Step 4: final verification ----------
Write-Host "`n=== Final Verification ===" -ForegroundColor Cyan
$a = git rev-list --count main..develop
$b = git rev-list --count develop..main
Write-Host "  main..develop = $a  (expect 0)"
Write-Host "  develop..main = $b  (expect 0)"
git tag --list "v0.4.*"

if ($a -eq 0 -and $b -eq 0) {
    Write-Host "`n[OK] Release $Version done, branches aligned" -ForegroundColor Green
} else {
    Write-Host "`n[WARN] branches NOT aligned, please check manually" -ForegroundColor Red
    exit 1
}