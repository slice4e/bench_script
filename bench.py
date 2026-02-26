import redis
import sys
import subprocess
import os
import statistics

# When piping to `tee`, Python may buffer stdout/stderr (no TTY) and you won't
# see progress until the process exits. Force line-buffered output.
try:
    sys.stdout.reconfigure(line_buffering=True)
    sys.stderr.reconfigure(line_buffering=True)
except Exception:
    pass

prefix = 'bench'  # Default prefix to avoid filenames starting with '-'
if len(sys.argv) > 1:
    prefix = sys.argv[1]

# Number of iterations per test for more stable results
NUM_ITERATIONS = 3

# Create output directory for results
output_dir = "results"
os.makedirs(output_dir, exist_ok=True)

r = redis.StrictRedis(host='localhost', port=6379, charset='ascii', decode_responses=True)

#sizes = [32, 1000, 10000, 100000, 1000000, 10000000]
#keycnt = [2, 4, 8, 16, 64]  
sizes = [10000, 100000, 1000000, 10000000]
keycnt = [8, 16, 64]  

# Test time in seconds (not minutes!)
# For quick benchmarks: 5-10 seconds is usually enough to get stable results
TEST_TIME = 10  # Same duration for all tests for consistent comparison

def run_benchmark(memtier_cmd, test_time, curr_prefix, iteration):
    """Run a single benchmark iteration and return (ops_sec, latency)"""
    full_cmd = "numactl -m 1 taskset -c 41 memtier_benchmark --test-time={} --command='{}' --hdr-file-prefix={}_iter{} --hide-histogram".format(
        test_time, memtier_cmd.strip(), curr_prefix, iteration)
    
    process = subprocess.run(full_cmd, shell=True, capture_output=True, text=True)
    
    # Parse ops/sec and latency from output
    ops_sec = 0.0
    latency = 0.0
    for line in process.stdout.strip().split('\n'):
        if 'Totals' in line or 'Bitops' in line:
            parts = line.split()
            if len(parts) >= 3:
                try:
                    ops_sec = float(parts[1])
                    latency = float(parts[2])
                except ValueError:
                    pass
    
    return ops_sec, latency, process.stdout

def run_test_with_iterations(op, sz, cnt, memtier_cmd, keys_desc):
    """Run a test NUM_ITERATIONS times and report average/stddev"""
    curr_prefix = os.path.join(output_dir, "{}_{}_{}_{}".format(prefix, op, sz, cnt))
    
    print(f"\n[{op.upper()}] size={sz} keys={keys_desc} time={TEST_TIME}s x {NUM_ITERATIONS} iterations")
    
    ops_results = []
    lat_results = []
    all_output = []
    
    for i in range(1, NUM_ITERATIONS + 1):
        ops_sec, latency, output = run_benchmark(memtier_cmd, TEST_TIME, curr_prefix, i)
        ops_results.append(ops_sec)
        lat_results.append(latency)
        all_output.append(f"=== Iteration {i} ===\n{output}")
        print(f"  iter{i}: {ops_sec:,.0f} ops/sec, {latency:.2f}ms latency")
    
    # Calculate statistics
    avg_ops = statistics.mean(ops_results)
    avg_lat = statistics.mean(lat_results)
    if NUM_ITERATIONS > 1:
        stddev_ops = statistics.stdev(ops_results)
        stddev_lat = statistics.stdev(lat_results)
        cv_ops = (stddev_ops / avg_ops * 100) if avg_ops > 0 else 0  # Coefficient of variation
        print(f"  AVG: {avg_ops:,.0f} ops/sec (±{stddev_ops:,.0f}, CV={cv_ops:.1f}%), {avg_lat:.2f}ms latency")
    else:
        stddev_ops = 0
        print(f"  AVG: {avg_ops:,.0f} ops/sec, {avg_lat:.2f}ms latency")
    
    # Write combined log file with all iterations and summary
    log_file = f"{curr_prefix}_log.txt"
    with open(log_file, 'w') as f:
        f.write(f"Test: {op.upper()} size={sz} keys={keys_desc}\n")
        f.write(f"Iterations: {NUM_ITERATIONS}\n")
        f.write(f"Average Ops/sec: {avg_ops:.2f}\n")
        f.write(f"Average Latency: {avg_lat:.5f}\n")
        if NUM_ITERATIONS > 1:
            f.write(f"StdDev Ops/sec: {stddev_ops:.2f}\n")
        f.write("\n" + "=" * 60 + "\n\n")
        f.write("\n".join(all_output))

for sz in sizes:
    for cnt in keycnt:
        r.flushall()
        memtier_cmd="numactl -m 1 taskset -c 41 memtier_benchmark --command='set __key__ __data__' -c1 -t1 -n{} -d{} --randomize -R".format(cnt, sz)
        subprocess.run(memtier_cmd, shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        keys = r.keys('memtier-*')
        assert(len(keys) == cnt), f"Expected {cnt} keys, got {len(keys)}"

        # TEMP: benchmark BITOP ONE only.
        # Commented out other ops to focus on BITOP_ONE while iterating.
        # ops = ['and', 'or', 'xor']
        # if cnt >= 2:
        #     ops.extend(['diff', 'andor', 'one'])
        ops = ['one']
        
        for op in ops:
            memtier_cmd = 'bitop {} dst_{} '.format(op, op)
            for key in keys:
                memtier_cmd += key + ' '
            
            run_test_with_iterations(op, sz, cnt, memtier_cmd.strip(), cnt)

        # TEMP: skip BITOP NOT while focusing on BITOP ONE.
        # single_key = keys[0]
        # op = 'not'
        # memtier_cmd = f'bitop {op} dst_{op} {single_key}'
        # run_test_with_iterations(op, sz, 1, memtier_cmd, 1)

print("\n✅ Benchmark complete! Results in ./{}/".format(output_dir))
