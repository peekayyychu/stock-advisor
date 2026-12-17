import { spawnSync } from 'node:child_process';
import {
    copyFileSync, existsSync, mkdirSync, readFileSync, realpathSync, statSync, utimesSync, writeFileSync,
} from 'node:fs';
import { dirname, isAbsolute, join, relative, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('../', import.meta.url));
const staging = resolve(root, process.env.STOCK_ADVISOR_DOJO_DIR || '.dojo');
const fork = join(staging, 'ag-ui-fork');
const dojo = join(fork, 'apps', 'dojo');
const widgets = join(staging, 'widgets');
const build_state = join(staging, 'build-state');
const env = {
    ...process.env,
    COPILOTKIT_TELEMETRY_DISABLED: '1',
    NEXT_TELEMETRY_DISABLED: '1',
    NX_DAEMON: 'false',
    PYDANTIC_AI_URL: process.env.PYDANTIC_AI_URL || 'http://127.0.0.1:8080',
};

function run(command, args, cwd, capture = false) {
    const result = spawnSync(command, args, {
        cwd,
        env,
        encoding: 'utf8',
        maxBuffer: 8 * 1024 * 1024,
        stdio: capture ? ['ignore', 'pipe', 'inherit'] : 'inherit',
    });
    if (result.error) throw result.error;
    if (result.status !== 0) process.exit(result.status ?? (result.signal === 'SIGINT' ? 130 : 1));
    return result.stdout;
}

function npm(args, cwd) {
    if (process.platform === 'win32') {
        // These command arguments are fixed by the build and use paths relative to cwd.
        run('cmd.exe', ['/d', '/s', '/c', ['npm.cmd', ...args].join(' ')], cwd);
    } else {
        run('npm', args, cwd);
    }
}

function pnpm(args) {
    npm(['exec', '--yes', '--package=pnpm@10.33.4', '--', 'pnpm', ...args], fork);
}

function copy(source, destination) {
    const source_stat = statSync(source);
    const target_stat = statSync(destination, { throwIfNoEntry: false });
    if (target_stat?.size === source_stat.size &&
        Math.trunc(target_stat.mtimeMs) === Math.trunc(source_stat.mtimeMs)) return;
    mkdirSync(dirname(destination), { recursive: true });
    copyFileSync(source, destination);
    utimesSync(destination, source_stat.atime, source_stat.mtime);
}

function stage_sources() {
    console.log('Staging the vendored AG-UI workspace for the host build.');
    for (const path of run('git', ['ls-files', '-z', '--', 'ag-ui-fork'], root, true).split('\0')) {
        if (path) copy(join(root, path), join(staging, path));
    }
    for (const path of ['package.json', 'package-lock.json', 'src/widgets.js', 'src/charts.js', 'src/widgets.css']) {
        copy(join(root, 'web', path), join(widgets, path));
    }
}

function patch_source(file, find, replacement) {
    const source = readFileSync(file, 'utf8');
    if (!find.test(source)) throw new Error(`The vendored source changed. Review the Dojo integration in ${file}.`);
    writeFileSync(file, source.replace(find, replacement));
}

function set_build_script(file, script) {
    const package_json = JSON.parse(readFileSync(file, 'utf8'));
    package_json.scripts.build = script;
    writeFileSync(file, JSON.stringify(package_json, null, 2) + '\n');
}

function prepare_dojo() {
    const app = join(dojo, 'src', 'app');
    const layout = join(app, 'layout.tsx');
    patch_source(layout, /^      <head>\r?\n[\s\S]*?^      <\/head>\r?\n/m, '');
    patch_source(layout, /^(?:import (?:Script |\{ (?:PHProvider|ScarfPixel) \})[^\r\n]*|const REO_KEY = [^\r\n]*|        <\/?PHProvider>|          <ScarfPixel \/>)\r?\n/gm, '');

    const page = join(app, '[integrationId]', 'feature', '(v2)', 'agentic_chat', 'page.tsx');
    patch_source(page, /^"use client";\r?\n/, '$&import StockChat from "@/components/stock-advisor/stock-chat";\n');
    patch_source(page, /^  const \{ integrationId \} = React\.use\(params\);$/m,
        '$&\n  if (integrationId === "pydantic-ai") return <StockChat />;');
    patch_source(join(dojo, 'next.config.ts'), /^const nextConfig: NextConfig = \{\r?\n/m,
        '$&  experimental: { cpus: 2 },\n');

    // Keep the optional SDK export dynamic so Webpack accepts the locked older SDK.
    patch_source(join(fork, 'integrations', 'aws-strands', 'typescript', 'src', 'utils.ts'),
        /\(strandsSdk as \{ AudioBlock\?: unknown \}\)\.AudioBlock/,
        'Reflect.get(strandsSdk, "AudioBlock")');

    const component = join(dojo, 'src', 'components', 'stock-advisor');
    for (const file of ['stock-chat.tsx', 'widgets.d.mts']) {
        copy(join(root, 'scripts', 'dojo', file), join(component, file));
    }
    copy(join(widgets, 'src', 'widgets.css'), join(component, 'widgets.css'));
    npm(['ci', '--no-audit', '--no-fund'], widgets);
    npm(['exec', '--no', '--', 'esbuild', 'src/widgets.js', '--bundle', '--format=esm',
        '--outfile=widgets.mjs'], widgets);
    copy(join(widgets, 'widgets.mjs'), join(component, 'widgets.mjs'));
}

function prepare_langgraph() {
    const langgraph = join(fork, 'integrations', 'langgraph', 'typescript');
    const manifest = join(langgraph, 'package.json');
    if (JSON.parse(readFileSync(manifest, 'utf8')).version !== '0.0.48') {
        throw new Error('Review the prebuilt LangGraph release for this vendor revision.');
    }
    // The matching release includes the compiled entries used by Dojo.
    npm(['pack', '--ignore-scripts', '@ag-ui/langgraph@0.0.48'], staging);
    run('tar', ['-xf', join(staging, 'ag-ui-langgraph-0.0.48.tgz'),
        '--strip-components=1', '-C', langgraph, 'package/dist'], staging);
    set_build_script(manifest,
        'node -e "require(\'node:fs\').accessSync(\'dist/index.mjs\'); require(\'node:fs\').accessSync(\'dist/middlewares/index.mjs\')"');
}

function contains(directory, location) {
    const path = relative(directory, location);
    return !isAbsolute(path) && path !== '..' && !path.startsWith(`..${sep}`);
}

function build(production) {
    mkdirSync(staging, { recursive: true });
    const source = realpathSync(join(root, 'ag-ui-fork'));
    const destination = existsSync(fork) ? realpathSync(fork) : join(realpathSync(staging), 'ag-ui-fork');
    if (contains(source, destination) || contains(destination, source)) {
        throw new Error('Set STOCK_ADVISOR_DOJO_DIR to a build directory separate from the vendored source.');
    }
    writeFileSync(build_state, 'building\n');
    stage_sources();
    prepare_dojo();
    pnpm(['install', '--frozen-lockfile']);
    prepare_langgraph();
    set_build_script(join(dojo, 'package.json'), [
        'tsx scripts/generate-content-json.ts',
        production ? ' && next build --webpack' : '',
    ].join(''));
    pnpm(['exec', 'nx', 'run', 'demo-viewer:build', '--parallel=2', '--outputStyle=stream']);
    if (production && !existsSync(join(dojo, '.next', 'BUILD_ID'))) {
        throw new Error('The production build did not produce a Next.js build ID.');
    }
    writeFileSync(build_state, production ? 'production\n' : 'development\n');
}

function serve(command) {
    const next = join(dojo, 'node_modules', 'next', 'dist', 'bin', 'next');
    const state = existsSync(build_state) ? readFileSync(build_state, 'utf8').trim() : '';
    if (!existsSync(next) || !['development', 'production'].includes(state)) {
        throw new Error('Run node scripts/dojo.mjs build first.');
    }
    if (command === 'start' && (state !== 'production' || !existsSync(join(dojo, '.next', 'BUILD_ID')))) {
        throw new Error('Run node scripts/dojo.mjs build --production first, or use node scripts/dojo.mjs dev.');
    }
    const flags = command === 'dev' ? ['--webpack'] : [];
    run(process.execPath, [next, command, ...flags, '--hostname', '127.0.0.1', '--port', '3000'], dojo);
}

function main() {
    const [command, ...options] = process.argv.slice(2);
    if (command === 'build' && (!options.length || (options.length === 1 && options[0] === '--production'))) {
        build(options.includes('--production'));
    } else if ((command === 'start' || command === 'dev') && !options.length) {
        serve(command);
    } else {
        console.log('Usage: node scripts/dojo.mjs build [--production] | dev | start');
        if (command && command !== '--help') process.exitCode = 1;
    }
}

try {
    main();
} catch (error) {
    console.error(error.message);
    process.exitCode = 1;
}
