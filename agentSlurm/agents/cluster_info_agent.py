import subprocess
import shutil
import datetime
from typing import Dict, Any, List
from agentSlurm.agents.base_agent import BaseAgent
from agentSlurm.models.job_context import JobContext, ClusterStatus

class ClusterInfoAgent(BaseAgent):
    """
    Retrieves live information about the Slurm cluster status (nodes, partitions, etc.).
    Useful for providing context-aware recommendations (e.g., "partition 'gpu' is full").
    """

    def __init__(self):
        super().__init__(agent_id="Cluster Info Agent")
        self.sinfo_path = shutil.which("sinfo")
        self.squeue_path = shutil.which("squeue")

    def run(self, context: JobContext) -> JobContext:
        """
        Fetch cluster status and populate context.cluster_status.
        """
        self.log_trace(context, "Fetching live cluster status")
        
        status = ClusterStatus(
            timestamp=datetime.datetime.now().isoformat(),
            partitions=[],
            nodes_total=0,
            nodes_idle=0,
            nodes_alloc=0
        )

        if self.sinfo_path:
            try:
                # Run sinfo to get partition and node stats
                # Format: Partition,Avail,Nodes,State
                # We use -h (no header) -o "%P|%a|%D|%T" (Partition|Avail|Nodes|State)
                cmd = [self.sinfo_path, "-h", "-o", "%P|%a|%D|%T"]
                result = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
                
                if result.returncode == 0:
                    status.raw_sinfo = result.stdout
                    self._parse_sinfo(status, result.stdout)
                else:
                    self.log_trace(context, "sinfo command failed", {"stderr": result.stderr})
                    
            except Exception as e:
                self.log_trace(context, "Error running sinfo", {"error": str(e)})
        else:
            self.log_trace(context, "sinfo command not found, skipping live cluster check")
            status.raw_sinfo = "sinfo command not available (local mode)"

        context.cluster_status = status
        
        self.log_trace(context, "Cluster status fetched", {
            "partitions": len(status.partitions),
            "nodes_total": status.nodes_total,
            "nodes_idle": status.nodes_idle
        })
        
        return context

    def _parse_sinfo(self, status: ClusterStatus, output: str):
        """
        Parse raw sinfo output into structured data.
        """
        # Simple parsing logic
        # Example line: "partition*|up|4|idle"
        # Note: sinfo output can be multiline per partition if states differ
        
        partitions_map = {} # Map partition name to aggregate stats
        
        for line in output.strip().split('\n'):
            parts = line.split('|')
            if len(parts) < 4:
                continue
                
            p_name = parts[0].replace('*', '') # Remove default flag
            p_avail = parts[1]
            try:
                p_nodes = int(parts[2])
            except ValueError:
                p_nodes = 0
            p_state = parts[3]
            
            # Update global stats
            status.nodes_total += p_nodes
            if "idle" in p_state:
                status.nodes_idle += p_nodes
            elif "alloc" in p_state or "mix" in p_state:
                status.nodes_alloc += p_nodes

            # Update partition stats
            if p_name not in partitions_map:
                partitions_map[p_name] = {
                    "name": p_name,
                    "state": p_avail,
                    "total_nodes": 0,
                    "idle_nodes": 0
                }
            
            partitions_map[p_name]["total_nodes"] += p_nodes
            if "idle" in p_state:
                partitions_map[p_name]["idle_nodes"] += p_nodes
        
        status.partitions = list(partitions_map.values())
