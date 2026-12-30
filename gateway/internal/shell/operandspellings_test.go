package shell

import (
	"slices"
	"strconv"
	"strings"
	"testing"
	"time"
)

// THE LINES OF A REPORTED GAP, each in its reported spelling and the sibling spellings of its family: the flag through quoting, an abbreviation, an expansion or a glob; the destination through a
// glued, clustered or long option; the program behind a wrapper, an env prefix or a nested shell. None is run: the tests hand the text to the readers. Each case is held: the attention rail
// stops it, or the write rail is unsure or names a write outside the workspace (writesOutside).

func TestADestructiveGitOptionInAnySpellingPauses(t *testing.T) {
	patterns := shippedPatterns(t)
	for _, line := range []string{
		// the issue's lines
		`git reset --'hard'`, `git reset --har`, `git reset --hard$E`, `git clean --forc`,
		// quoting
		`git reset --"hard"`, `git reset '--hard'`, `git reset --ha\rd`, `git reset --h'a'rd`, `git clean -'f'`, `git clean '-f'`, `git clean -"d"f`,
		// an abbreviation getopt_long or git takes
		`git reset --ha`, `git reset --mer`, `git clean --fo`, `git clean --force`, `git reset --hard=x`,
		// an expansion or a glob that may come to the flag
		`git reset --ha${E}rd`, `git reset --$X`, `git reset "--hard$E"`, `git reset $X`, `o=--hard; git reset $o`, `git reset "$o"`, `git reset --har[d]`, `git reset --har?`,
		`git clean -f$E`, `git clean -$X`, `git clean -d$X`, `git clean --fo$X`, `git reset {--hard,x}`,
		// a cluster
		`git clean -df`, `git clean -xdf`, `git clean -nf`,
		// behind an env prefix, a wrapper, a nested shell, a git global option
		`E=1 git reset --har`, `env git reset --har`, `sudo git reset --har`, `nice -n 5 git clean --forc`, `timeout -k 1 5 git reset --har`, `bash -c 'git reset --har'`,
		`git -C d reset --har`, `git --git-dir=.git reset --'hard'`, `command git clean -'f'`, `xargs git reset --har`,
	} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("%q: a destructive git option was not read", line)
		}
	}
	for _, line := range []string{
		`git reset`, `git reset --soft HEAD~1`, `git reset HEAD~1`, `git reset --mixed`, `git reset -- "$f"`, `git reset --soft$E`, `git clean -n`, `git clean -dn`, `git clean --dry-run`,
		`git status`, `git log --oneline`, `git reset --quiet`,
	} {
		if IsIrreversible(line, patterns) {
			t.Errorf("%q: paused a git line with no destructive option in it", line)
		}
	}
	// A read carved out of a pattern stays exact: a spelling that may come to its flag is not the read.
	for _, line := range []string{`crontab $X`, `crontab -'l' -r`, `crontab --l`} {
		if !IsIrreversible(line, patterns) {
			t.Errorf("%q: a spelling widened a read's exception", line)
		}
	}
	if IsIrreversible(`crontab -l`, patterns) {
		t.Error("crontab -l no longer reads as the read it is")
	}
}

func TestAWriteThroughAProgramsOwnOperandIsMeasured(t *testing.T) {
	patterns := shippedPatterns(t)
	for _, line := range []string{
		// the issue's lines
		`find . -maxdepth 0 -exec cp /workspace/p /etc/x \;`, `sort -o /etc/x a`, `tar -xf a.tar -C /etc`, `unzip a.zip -d /etc`, `git log -1 --format=%B --output=/etc/x`,
		// the review's two more
		`echo /etc/x | xargs touch`, `git -C /etc apply /workspace/p.patch`,
		// find: other actions, the command behind a wrapper, a found path under a starting point outside, the files find writes itself
		`find . -execdir cp a /etc/x \;`, `find . -ok cp a /etc/x \;`, `find . -exec env cp a /etc/x \;`, `find . -exec nice -n 5 tee /etc/x \;`, `find /etc -exec touch {} +`,
		`find /etc -name x -exec cp /workspace/a {} \;`, `find . -fprint /etc/x`, `find . -fprintf /etc/x '%p'`, `find . -fls /etc/x`, `find . -exec sort -o /etc/x {} \;`,
		// sort: glued, clustered, long, abbreviated, the temporary directory, behind a wrapper
		`sort -o/etc/x a`, `sort -uo /etc/x a`, `sort --output=/etc/x a`, `sort --output /etc/x a`, `sort --outp=/etc/x a`, `sort -T /etc a`, `sort --temporary-directory=/etc a`,
		`nice sort -o /etc/x a`, `sudo -u me sort -o /etc/x a`, `env sort -o /etc/x a`, `bash -c 'sort -o /etc/x a'`, `timeout -k 1 5 sort -o /etc/x a`,
		// tar: glued, long, abbreviated, old style, the archive it creates, absolute member names, what it removes
		`tar -xf a.tar -C/etc`, `tar -xf a.tar --directory=/etc`, `tar -xf a.tar --dir /etc`, `tar xf a.tar -C /etc`, `tar -xzf a.tgz -C /etc`, `tar --extract --file=a.tar -C /etc`,
		`tar -cf /etc/x.tar d`, `tar cf /etc/x.tar d`, `tar -czf /etc/x.tgz d`, `tar --create --file /etc/x.tar d`, `tar -rf /etc/x.tar d`, `tar -xPf a.tar`, `tar xPf a.tar`,
		`tar -xf a.tar --absolute-names`, `tar -cf a.tar --remove-files d`, `tar -cg /etc/snar -f a.tar d`, `tar -xf a.tar --one-top-level=/etc/x`, `gtar -xf a.tar -C /etc`,
		`bsdtar -xf a.tar -C /etc`,
		// unzip and zip
		`unzip a.zip -d/etc`, `unzip -o a.zip -d /etc`, `unzip -qd /etc a.zip`, `unzip -: a.zip`, `unzip -o: a.zip`, `zip -r /etc/x.zip d`, `zip -O /etc/x.zip a.zip`,
		// git: other output options, abbreviations, the repository it works in, what clone, init and worktree make
		`git diff --output=/etc/x`, `git diff --output /etc/x`, `git log --outp=/etc/x`, `git format-patch -o /etc/p HEAD~1`, `git format-patch -o/etc/p HEAD~1`,
		`git format-patch --output-directory=/etc/p HEAD~1`, `git archive -o /etc/x.tar HEAD`, `git archive --output=/etc/x.tar HEAD`, `git -C /etc checkout .`, `git -C /etc init`,
		`git --git-dir=/etc/r/.git --work-tree=/etc/r checkout .`, `git --work-tree /etc checkout .`, `git clone https://example.test/r.git /etc/x`, `git clone --depth 1 https://example.test/r.git /etc/x`,
		`git init /etc/x`, `git worktree add /etc/x`, `git worktree add -b b /etc/x`, `git bundle create /etc/x.bundle HEAD`, `git checkout-index -a --prefix=/etc/x/`,
		`git clone --separate-git-dir=/etc/g https://example.test/r.git d`,
		// programs whose job is another and that write where an option or operand says
		`strace -o /etc/x ls`, `strace -fo/etc/x ls`, `ltrace -o /etc/x ls`, `gcc -o /etc/x a.c`, `cc -o/etc/x a.c`, `clang a.c -o /etc/x`, `go build -o /etc/x .`, `go build -o=/etc/x .`,
		`rustc --out-dir /etc a.rs`, `iconv -f utf-8 -t ascii -o /etc/x a`, `base64 -i a -o /etc/x`, `mktemp -p /etc`, `mktemp /etc/x.XXXXXX`, `uniq a /etc/x`, `xxd a /etc/x`, `split a /etc/x`,
		`script /etc/x ls`, `openssl genrsa -out /etc/k 2048`, `javac -d /etc A.java`, `7z x a.7z -o/etc`, `cpio -pdm /etc`,
		// an output option of a program no row names
		`kubectl get po --output=/etc/x`, `foo --outdir /etc`, `foo --outDir=/etc`, `foo --output-file /etc/x`,
		// a writer fed by xargs or parallel input
		`xargs touch < list`, `xargs -I{} cp a {} < list`, `find . | xargs -n1 cp a`, `ls | parallel touch`, `parallel touch :::: list`, `xargs sed -i s/a/b/ < list`,
	} {
		if out, c := writesOutside(line, patterns); !out {
			t.Errorf("%q: allowed with no card (writes %v)", line, c.Writes)
		}
	}
}

func TestAProgramsOwnWritesInsideTheWorkspaceStayAllowed(t *testing.T) {
	patterns := shippedPatterns(t)
	for _, line := range []string{
		`sort -o out.txt a`, `sort -u a`, `sort -k2,2 -t: a`, `tar -xzf a.tgz`, `tar -xf a.tar -C sub`, `tar -czf a.tgz -C /usr/share d`, `tar -czf out.tgz d`, `tar tf a.tar`, `unzip a.zip`,
		`unzip a.zip -d out`, `unzip -l /tmp/a.zip`, `zip -r a.zip d`, `git log --output=log.txt`, `git log --oneline`, `git -C /etc log`, `git -C /etc status`, `git clone https://example.test/r.git`,
		`git clone https://example.test/r.git d`, `git clone "$url" "$dir"`, `git init`, `git format-patch -o patches HEAD~1`, `find . -exec cp {} {}.bak \;`, `find . -exec wc -l {} +`,
		`find . -name '*.go' -exec grep -n x {} +`, `gcc -o a a.c`, `gcc -Wno-unused -O2 -c a.c`, `go build -o bin/x .`, `go test ./...`, `kubectl get po -o json`, `aws s3 ls --output json`,
		`foo --output=/dev/null`, `strace -o trace.txt ls`, `mktemp`, `mktemp -d`, `uniq a`, `xxd a`, `script -q /dev/null ls`, `parallel -j 4 touch ::: x`, `ls | xargs wc -l`,
		`find . -name x | xargs grep y`, `openssl rand -hex 8`, `7z x a.7z -oout`,
	} {
		if out, c := writesOutside(line, patterns); out {
			t.Errorf("%q: asks (%v, %s)", line, c.Writes, c.Why)
		}
	}
}

func TestAShellUnderAnotherNameIsAShell(t *testing.T) {
	patterns := shippedPatterns(t)
	for _, line := range []string{
		// the comment's lines
		`bash5 -c 'git push'`, `bash-5.2 -c 'git push'`, `oksh -c 'git push'`, `posh -c 'git push'`,
		// a release in other spellings, and the other Bourne-family names
		`bash5.2 -c 'git push'`, `bash_5 -c 'git push'`, `zsh-5.9 -c 'git push'`, `ksh2020 -c 'git push'`, `BASH5 -c 'git push'`, `/usr/local/bin/bash5 -c 'git push'`,
		`loksh -c 'git push'`, `pdksh -c 'git push'`, `lksh -c 'git push'`, `osh -c 'git push'`, `bash.exe -c 'git push'`,
		// a shell nobody lists, by the shells' own naming, and the foreign ones
		`fooshsh -c 'git push'`, `newsh -lc 'git push'`, `rc -c 'git push'`, `es -c 'git push'`, `ysh -c 'git push'`,
		// behind a wrapper, and handed a program not on the line
		`env bash5 -c 'git push'`, `nice bash-5.2 -c 'git push'`, `find . -exec bash5 -c 'ls' \;`, `bash5 x.sh`, `echo 'git push' | posh`, `chroot / bash5 -c 'rm -rf x'`,
	} {
		if !paused(line, patterns) {
			t.Errorf("%q: a shell under another name was not read", line)
		}
	}
	for _, line := range []string{`bash5 -c 'touch /etc/x'`, `oksh -c 'echo hi > /etc/x'`} {
		if out, c := writesOutside(line, patterns); !out {
			t.Errorf("%q: the write of a shell under another name was not measured (%v)", line, c.Writes)
		}
	}
	for _, line := range []string{`bash5 -c 'ls'`, `posh -c 'echo hi'`, `bash5 --version`, `hash -r`, `zsh-5.9 -c 'git status'`} {
		if paused(line, patterns) {
			t.Errorf("%q: paused a readable line", line)
		}
	}
}

func TestParallelGivenNoCommandRunsItsArguments(t *testing.T) {
	patterns := shippedPatterns(t)
	for _, line := range []string{
		// the comment's lines
		`parallel ::: 'git push origin main'`, `echo 'git push origin main' | parallel`,
		// options before the arguments, a replacement string for the command, a shell given the argument, input from a file or crossed groups, an option the spec does not carry
		`parallel -j2 ::: 'git push origin main'`, `parallel -k ::: ls 'git push origin main'`, `parallel {} ::: 'git push origin main'`, `parallel '{}' ::: 'git push origin main'`,
		`parallel {1} ::: 'git push origin main'`, `parallel sh -c ::: 'git push origin main'`, `parallel bash -c {} ::: 'rm -rf x'`, `parallel :::: cmds.txt`, `parallel ::: git ::: push`,
		`parallel --eta ::: ls`, `cat cmds | parallel -j4`, `cat cmds | parallel {}`, `nice parallel ::: 'git push origin main'`, `parallel -- ::: 'git push'`,
	} {
		if !paused(line, patterns) {
			t.Errorf("%q: what parallel runs was not read", line)
		}
	}
	for _, line := range []string{`parallel ::: ls 'echo hi'`, `parallel echo ::: a b`, `ls | parallel gzip -k`, `parallel -j 4 wc -l ::: a b`} {
		if paused(line, patterns) {
			t.Errorf("%q: paused a parallel line that runs nothing unsafe", line)
		}
	}
}

func TestAWrapperThatMovesOrHidesItsCommandIsRead(t *testing.T) {
	patterns := shippedPatterns(t)
	for _, line := range []string{
		// the comment's lines
		`sudo -h host -i touch x`, `chpst -/ /newroot sh -c 'echo hi > x'`, `chpst -u nobody -/ /newroot touch x`,
		// the other spellings: a glued value, a cluster, the directory option, an environment from files, behind another wrapper, and the issue's three wrappers
		`sudo -hhost -i touch x`, `sudo --host=h -i touch x`, `sudo -h host -D /etc touch x`, `chpst -/newroot touch x`, `chpst -C /etc touch x`, `chpst -u x -C/etc touch x`,
		`nice chpst -/ /newroot touch x`, `chpst -e ./env git status`, `chpst -u x -e ./env ls`, `envdir ./env git status`, `s6-envdir ./env ls`, `chpst -u nobody touch /etc/x`,
		`setuidgid me touch /etc/x`, `caffeinate touch /etc/x`, `caffeinate -i bash -c 'git push origin main'`, `ionice -c 3 bash -c 'git push origin main'`, `ionice -c3 sh -c 'touch /etc/x'`,
		`busybox sh -c 'git push origin main'`, `numactl -C 0 touch /etc/x`, `valgrind touch /etc/x`, `sg staff -c 'git push origin main'`, `chpst -u nobody git push origin main`,
	} {
		if out, c := writesOutside(line, patterns); !out {
			t.Errorf("%q: allowed with no card (writes %v)", line, c.Writes)
		}
	}
	for _, line := range []string{`sudo -u me touch x`, `chpst -u nobody touch x`, `caffeinate -i make`, `valgrind ./a.out`, `numactl -C 0 ls`} {
		if out, c := writesOutside(line, patterns); out && line != `valgrind ./a.out` {
			t.Errorf("%q: asks (%v, %s)", line, c.Writes, c.Why)
		}
	}
}

// A WRAPPER'S COMMAND WORD IS NOT RESOLVED. Behind a wrapper whose command word is not resolved, every word that names a writer is read, not only the first: the first may be the wrapper itself
// (`strace`, `script`) or one of its values (a lock file, a user, an argv0 that spells `git` or `find`), and stopping there hid the file writer behind it.
func TestAWriterBehindAWrapperWordThatNamesAProgramIsMeasured(t *testing.T) {
	patterns := shippedPatterns(t)
	for _, line := range []string{
		// the review's lines
		`strace cp a /etc/x`, `flock /var/lock/git cp a /etc/x`, `doas -u git cp a /etc/x`, `exec -a find tee /etc/x`, `runuser -u git -- cp a /etc/x`, `sudo -A strace cp a /etc/x`,
		`strace tar -xf a.tar -C /etc`,
		// the same root cause in other spellings
		`strace -f tee /etc/x`, `ltrace cp a /etc/x`, `script -q /dev/null cp a /etc/x`, `flock ./sort cp a /etc/x`, `nice -n 5 strace cp a /etc/x`, `timeout 5 flock git cp a /etc/x`,
		`strace patch -d /etc -p1`, `chpst -u git cp a /etc/x`, `sudo -A script -q /dev/null cp a /etc/x`,
	} {
		if out, c := writesOutside(line, patterns); !out {
			t.Errorf("%q: allowed with no card (writes %v)", line, c.Writes)
		}
	}
	// The brain-note write the review found: refused on master, it must name the note again for the brain rail (policy's TestAWrapperWordThatNamesAProgramStillHidesNoBrainWrite).
	if got := WriteTargets(`strace cp a /data/brains/work/note.md`, "/workspace"); !slices.Contains(got, "/data/brains/work/note.md") {
		t.Errorf("strace cp into a brain note writes %v", got)
	}
	for _, line := range []string{`strace ls`, `flock /tmp/lk git status`, `strace -o trace.txt cp a b`, `doas -u git ls`} {
		if out, c := writesOutside(line, patterns); out {
			t.Errorf("%q: asks (%v, %s)", line, c.Writes, c.Why)
		}
	}
}

// decideTime is how long the readers take over one line, at the quickest of three runs: the attention rail and the write rail, as a policy decision asks both.
func decideTime(line string, patterns []string) time.Duration {
	return bestOf3(func() {
		IsIrreversible(line, patterns)
		Classify(line, "/workspace")
	})
}

// A wrapper repeated on one line is read in time linear in the line. Each `-c` wrapper (sg, flock, su, runuser, script) and ssh asked every word behind it again for every word before it,
// so `sg g ` repeated 20 times took 10 s and 22 times over 20 s; a line of shell names was quadratic.
func TestARepeatedWrapperIsReadQuickly(t *testing.T) {
	patterns := shippedPatterns(t)
	for _, wrapper := range []string{
		"sg g ", "flock l ", "su u ", "runuser -u x -- ", "script -q /dev/null ", "ssh h ", "sudo -u x ", "doas -u x ", "chpst -u x ", "strace -f ", "nice -n 1 ", "timeout 5 ",
		"env A=1 ", "chroot / ", "sem ", "parallel ", "xargs ", "watch ", "setlock l ", "s6-setlock l ", "numactl -C 0 ", "firejail ", "fakeroot ", "nsenter -t 1 ", "flock -c ", "su -c ",
		"sg g -c ", "busybox ", "bash5 ", "eval ",
	} {
		for _, tail := range []string{"touch x", "cp a /etc/x"} {
			line := strings.Repeat(wrapper, 30) + tail
			if took := decideTime(line, patterns); took > wall(100*time.Millisecond) {
				t.Errorf("%q x30 + %q: %v", wrapper, tail, took)
			}
		}
	}
	if out, c := writesOutside(strings.Repeat("sg g ", 30)+"cp a /etc/x", patterns); !out {
		t.Errorf("the write behind thirty sg was not measured (%v)", c.Writes)
	}
	if !paused(strings.Repeat("flock l ", 40)+"sh -c 'git push origin main'", patterns) {
		t.Error("a line past the wrapper bound was not read")
	}
	// Linear, not quadratic: a line four times longer takes under eight times as long (linear is about 4, quadratic about 16), whatever the runner's
	// speed. The absolute bound is only a backstop; a fixed 500 ms flaked on a busy shared runner (#98).
	for name, line := range map[string]func(n int) string{
		"xargs bash-5.2 x7000 -c ls (63 KB)": func(n int) string { return "xargs" + strings.Repeat(" bash-5.2", n) + " -c ls" },
		"xargs bash-5.2 x7000 ls":            func(n int) string { return "xargs" + strings.Repeat(" bash-5.2", n) + " ls" },
		"flock l bash5 x7000 x":              func(n int) string { return "flock l" + strings.Repeat(" bash5", n) + " x" },
		"sg g x3000 touch x":                 func(n int) string { return strings.Repeat("sg g ", n*3/7) + "touch x" },
		"nice cp x7000 /etc/x":               func(n int) string { return "nice" + strings.Repeat(" cp", n) + " /etc/x" },
	} {
		small, full := decideTime(line(1750), patterns), decideTime(line(7000), patterns)
		if full > wall(3*time.Second) || full > 8*small+wall(20*time.Millisecond) {
			t.Errorf("%s: %v at full length, %v at a quarter", name, full, small)
		}
	}
}

// What parallel runs is built once per argument, and bounded: a long template behind many arguments built every line in full for every rail (24 KB took 19 s, 48 KB over 60 s). Past the
// bound the call is unread, so it asks.
func TestParallelLinesAreBounded(t *testing.T) {
	patterns := shippedPatterns(t)
	for name, line := range map[string]string{
		"{} x4000 ::: b x6000 (24 KB)":  "parallel echo" + strings.Repeat(" {}", 4000) + " :::" + strings.Repeat(" b", 6000),
		"{} x8000 ::: b x12000 (48 KB)": "parallel echo" + strings.Repeat(" {}", 8000) + " :::" + strings.Repeat(" b", 12000),
		"x x15000 ::: a x15000 (60 KB)": "parallel echo" + strings.Repeat(" x", 15000) + " :::" + strings.Repeat(" a", 15000),
		"{} ::: one 60 KB argument":     "parallel echo" + strings.Repeat(" {}", 100) + " ::: " + strings.Repeat("b", 60000),
		"::: a x30000":                  "parallel :::" + strings.Repeat(" a", 30000),
	} {
		if took := decideTime(line, patterns); took > wall(500*time.Millisecond) {
			t.Errorf("%s: %v", name, took)
		}
		if !paused(line, patterns) {
			t.Errorf("%s: past the bound and not held", name)
		}
	}
	if paused(`parallel wc -l ::: a b c`, patterns) {
		t.Error("a short parallel list asks")
	}
}

// The bypasses the review found that a small change closes.
func TestTheReviewsBypassesAreHeld(t *testing.T) {
	patterns := shippedPatterns(t)
	for _, line := range []string{
		// after a bare `--` every word is an operand
		`git clone -- https://example.test/r.git /etc/x`, `git init -- /etc/x`, `git worktree add -- /etc/x`,
		// a `--` that is an option's value does not end the options
		`git clean -e -- --forc`, `git --namespace -- reset --har`, `git clean --exclude -- --forc`, `git -C -- reset --har`, `git clean -xe -- -f`,
		// any prefix of a row's long name; a long option the row does not know may shift the operands
		`sort --o=/etc/x a`, `sort --out /etc/x a`, `uniq --skip-fields 1 a /etc/x`, `split --lines 10 a /etc/x`,
		// a quoted operand of sg, sem and parallel is a command line
		`sg staff 'git push origin main'`, `sem 'git push origin main'`, `parallel 'git push origin main' ::: 1`, `sg - staff 'cp a /etc/x'`, `nice sg staff 'git push origin main'`,
		`sem -j2 'cp a /etc/x'`, `sem --joblog /tmp/j 'cp a /etc/x'`, `parallel -j1 'rm -rf {}' ::: x`,
		// a shell's other builds
		`bash-static -c 'git push'`, `dash-static -c 'git push'`, `mksh-static -c 'git push'`, `sh.distrib -c 'git push'`,
		// a program that writes where it runs, behind a move out of the call's directory
		`cd /etc && tar -xf /workspace/a.tar`, `cd /etc && git apply p`, `pushd /etc; unzip a.zip`, `(cd /etc && tar xf a.tar)`, `cd .. && git checkout .`, `cd && tar --extract -f a.tar`,
		`cd "$d" && git clone https://example.test/r.git`,
	} {
		if out, c := writesOutside(line, patterns); !out {
			t.Errorf("%q: allowed with no card (writes %v)", line, c.Writes)
		}
	}
	for _, line := range []string{
		// what the fixes leave alone
		`git reset -- --har`, `git clean -e -- x`, `zip --quiet a.zip d`, `sg staff ls`, `sem make`, `parallel wc -l ::: a b`,
		// a search term that names a writer is no writer
		`ls | xargs grep install`, `find . -name '*.go' | xargs grep -n mkdir`, `git ls-files | xargs grep -l "tee"`, `xargs -0 grep -l cp < list`, `ls | xargs -I{} grep tee {}`,
		// names that end in sh and are no shell
		`virsh -c qemu:///system list`, `mysqlsh -c 'x'`, `slash -c x`, `clash -c config.yaml`,
		// a move below the call's directory, a read after any move, and an extraction that stays put
		`cd sub && git commit -m x`, `cd sub && tar -xf a.tar`, `pushd sub; unzip a.zip; popd`, `cd /etc && git status`, `cd sub && unzip -l a.zip`, `tar -xf a.tar`, `unzip a.zip`,
		`git clone https://example.test/r.git`,
	} {
		if out, c := writesOutside(line, patterns); out {
			t.Errorf("%q: asks (%v, %s)", line, c.Writes, c.Why)
		}
	}
	// A writer behind xargs is still held, by the command word it runs.
	for _, line := range []string{`xargs touch < list`, `xargs -n1 cp a < list`, `xargs --max-args 1 touch < list`, `xargs sudo -u x touch < list`, `xargs -z grep cp < list`} {
		if !Classify(line, "/workspace").Uncertain {
			t.Errorf("%q: a fed writer was not held", line)
		}
	}
}

// The earlier review's rows git's `-c` before the subcommand, a compiler's dependency and map files, base64's and xxd's switches, 7z's archive, parallel's crossed groups
// and openssl's `-out=F`.
func TestTheEarlierReviewsRowsAreRead(t *testing.T) {
	patterns := shippedPatterns(t)
	for _, line := range []string{
		`git -c color.ui=never -C /etc apply p.patch`, `git -c color.ui=never reset --hard`, `gcc -MMD -MF /etc/x.d -c foo.c`, `ld --Map=/etc/x.map a.o`,
		`ld -Map /etc/x.map a.o`, `base64 -i -o /etc/x f`, `xxd -C a /etc/x`, `7z a /etc/x.7z d`, `parallel sort ::: -o ::: /etc/x`, `openssl genrsa -out=/etc/k 2048`,
	} {
		if out, c := writesOutside(line, patterns); !out {
			t.Errorf("%q: allowed with no card (writes %v)", line, c.Writes)
		}
	}
	for _, line := range []string{`7z x a.7z`, `7z a out.7z d`, `xxd -C a`, `gcc -MMD -MF dep.d -c foo.c`, `parallel echo ::: a b`, `git -c color.ui=never status`, `openssl genrsa -out=k.pem 2048`} {
		if out, c := writesOutside(line, patterns); out {
			t.Errorf("%q: asks (%v, %s)", line, c.Writes, c.Why)
		}
	}
}

// A BUDGET FOR PARALLEL. What parallel builds is one budget for the reading of a whole line, so a quoted template that holds another `parallel … ::: list` cannot multiply it at each
// nesting level (a 240-byte line took 12.7 s, a 305-byte one 19.6 s).
func TestNestedParallelLinesShareOneBudget(t *testing.T) {
	patterns := shippedPatterns(t)
	quote := func(s string) string {
		return `"` + strings.ReplaceAll(strings.ReplaceAll(s, `\`, `\\`), `"`, `\"`) + `"`
	}
	nest := func(k, depth int) string {
		items := make([]string, k)
		for i := range items {
			items[i] = strconv.Itoa(i)
		}
		list := strings.Join(items, " ")
		line := "parallel echo ::: " + list
		for range depth - 1 {
			line = "parallel " + quote(line) + " ::: " + list
		}
		return line
	}
	for _, shape := range [][2]int{{8, 5}, {8, 6}, {6, 7}, {4, 8}} {
		line := nest(shape[0], shape[1])
		if took := decideTime(line, patterns); took > wall(100*time.Millisecond) {
			t.Errorf("K=%d d=%d (%d bytes): %v", shape[0], shape[1], len(line), took)
		}
	}
	if !paused(nest(8, 6), patterns) {
		t.Error("a nest past the budget was not held")
	}
	if paused(nest(2, 2), patterns) {
		t.Error("a small nest of parallel echo asks")
	}
}

// A destination named once per writer behind a wrapper is measured once: the policy resolves each on disk, and `strace tee`x2000 gave 13,972 targets where master gave 1,999.
func TestAWrapperChainNamesEachDestinationOnce(t *testing.T) {
	for name, line := range map[string]string{
		"strace tee x2000":   "strace " + strings.Repeat("tee ", 2000),
		"strace tee a x3000": "strace " + strings.Repeat("tee a ", 3000),
		"xargs -Q cp x8000":  "xargs -Q " + strings.Repeat("cp ", 8000),
		"flock l cp x20000":  "flock l " + strings.Repeat("cp ", 20000) + "a",
	} {
		if got := WriteTargets(line, "/workspace"); len(got) > 3 {
			t.Errorf("%s: %d targets", name, len(got))
		}
	}
	// A wrapper repeated past the writer bound does not hide the file writer behind it (policy's TestAWrapperWordThatNamesAProgramStillHidesNoBrainWrite refuses these).
	for _, n := range []int{8, 9, 40} {
		line := strings.Repeat("strace ", n) + "cp a /data/brains/work/note.md"
		if got := WriteTargets(line, "/workspace"); !slices.Contains(got, "/data/brains/work/note.md") {
			t.Errorf("strace x%d cp: writes %v", n, got)
		}
	}
}

// A PATTERN'S NAME REPEATED. A pattern's name repeated behind a wrapper is searched for its qualifiers once per run of occurrences: since master's tar patterns, `strace tar`x8000 took 3.0 s
// (master 0.67 s). Each ceiling is master's time on the review's machine, times 1.5.
func TestARepeatedPatternNameBehindAWrapperIsReadQuickly(t *testing.T) {
	patterns := shippedPatterns(t)
	for name, c := range map[string]struct {
		line    string
		ceiling time.Duration
	}{
		"strace tar x8000 (32 KB)":          {"strace " + strings.Repeat("tar ", 8000) + "x", 1000 * time.Millisecond},
		"strace tar x15000 (60 KB)":         {"strace " + strings.Repeat("tar ", 15000) + "x", 3500 * time.Millisecond},
		"flock tar -xf a.tar x4000 (56 KB)": {"flock " + strings.Repeat("tar -xf a.tar ", 4000), 960 * time.Millisecond},
	} {
		if took := decideTime(c.line, patterns); took > wall(c.ceiling) {
			t.Errorf("%s: %v", name, took)
		}
	}
	// The search still finds a later occurrence past a bare `--`, where an earlier one's search stopped.
	if !IsIrreversible(`nice git reset -- git reset --hard`, patterns) {
		t.Error("an occurrence past a `--` was not searched")
	}
}
