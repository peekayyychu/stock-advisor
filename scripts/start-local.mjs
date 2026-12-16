import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('../', import.meta.url));
const web = fileURLToPath(new URL('../web/', import.meta.url));

function run(command, args, cwd, shell = false) {
    const result = spawnSync(command, args, { cwd, shell, stdio: 'inherit' });
    if (result.error) {
        console.error(`Could not run ${command}. ${result.error.message}`);
    }
    if (result.status !== 0) {
        process.exit(result.status ?? (result.signal === 'SIGINT' ? 130 : 1));
    }
}

function run_npm(...args) {
    if (process.platform === 'win32') {
        // Windows npm is a command script. The launcher supplies all arguments.
        run(`npm.cmd ${args.join(' ')}`, [], web, true);
    } else {
        run('npm', args, web);
    }
}

function main() {
    run_npm('ci');
    run_npm('run', 'build');
    run('docker', ['compose', '--profile', 'chat', 'up', '--build', '--wait'], root);
    run(process.execPath, [
        'node_modules/vite/bin/vite.js', 'preview',
        '--host', '127.0.0.1', '--port', '5173', '--strictPort',
    ], web);
}

main();
