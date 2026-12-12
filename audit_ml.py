import os
import sys
sys.path.insert(0, r'E:\boot\backend')
os.environ['DATABASE_URL'] = 'postgresql://postgres:postgres@localhost:5433/egx'

# Check hardware and Python environment
import platform
import psutil
import torch
import sklearn
import xgboost
import lightgbm
import optuna
import shap

print("=== HARDWARE & ENVIRONMENT ===")
print(f"Platform: {platform.platform()}")
print(f"Processor: {platform.processor()}")
print(f"Python: {platform.python_version()}")
print(f"CPU cores (logical): {psutil.cpu_count(logical=True)}")
print(f"CPU cores (physical): {psutil.cpu_count(logical=False)}")
print(f"RAM total: {psutil.virtual_memory().total / (1024**3):.1f} GB")
print(f"RAM available: {psutil.virtual_memory().available / (1024**3):.1f} GB")

# GPU check
print(f"\nPyTorch CUDA available: {torch.cuda.is_available()}")
if torch.cuda.is_available():
    print(f"GPU: {torch.cuda.get_device_name(0)}")
    print(f"GPU memory: {torch.cuda.get_device_properties(0).total_memory / (1024**3):.1f} GB")
else:
    print("GPU: Not available (CPU only)")

print(f"\n=== ML LIBRARIES ===")
print(f"scikit-learn: {sklearn.__version__}")
print(f"XGBoost: {xgboost.__version__}")
print(f"LightGBM: {lightgbm.__version__}")
print(f"Optuna: {optuna.__version__}")
print(f"SHAP: {shap.__version__}")
print(f"PyTorch: {torch.__version__}")

# Check data for ML readiness
from app.database.session import SessionLocal
from sqlalchemy import text

db = SessionLocal()
try:
    print("\n=== ML DATA READINESS ===")
    
    # Feature snapshots quality
    fs = db.execute(text("""
        SELECT quality_status, COUNT(*) as cnt
        FROM feature_snapshots
        GROUP BY quality_status
    """)).all()
    print("Feature snapshots by quality:")
    for f in fs:
        print(f"  {f.quality_status}: {f.cnt}")
    
    # Opportunity scores by horizon
    os_ = db.execute(text("""
        SELECT horizon, 
               COUNT(*) as total,
               SUM(CASE WHEN eligible THEN 1 ELSE 0 END) as eligible,
               SUM(CASE WHEN listed THEN 1 ELSE 0 END) as listed,
               AVG(opportunity_score) as avg_score
        FROM opportunity_scores
        GROUP BY horizon
        ORDER BY horizon
    """)).all()
    print("\nOpportunity scores by horizon:")
    for o in os_:
        print(f"  Horizon {o.horizon}: total={o.total}, eligible={o.eligible}, listed={o.listed}, avg_score={o.avg_score:.2f}")
    
    # Forward evaluation outcomes
    fe = db.execute(text("""
        SELECT horizon, status, COUNT(*) as cnt
        FROM opportunity_forwards
        GROUP BY horizon, status
        ORDER BY horizon, status
    """)).all()
    print("\nForward evaluation outcomes:")
    for f in fe:
        print(f"  Horizon {f.horizon}, {f.status}: {f.cnt}")
    
    # Sample counts per horizon for training
    print("\n=== SAMPLE COUNTS PER HORIZON ===")
    for h in [1, 3, 5, 10, 20]:
        # Count stocks with sufficient history (60+ FINAL bars)
        cnt = db.execute(text("""
            SELECT COUNT(DISTINCT s.symbol)
            FROM stocks s
            JOIN prices_daily p ON p.stock_id = s.id
            WHERE p.status = 'FINAL'
            GROUP BY s.symbol
            HAVING COUNT(*) >= 60
        """)).scalar()
        print(f"  Stocks with 60+ FINAL bars: {cnt}")
        
        # Feature snapshots with quality OK
        fs_ok = db.execute(text("""
            SELECT COUNT(*) FROM feature_snapshots
            WHERE quality_status = 'OK'
        """)).scalar()
        print(f"  Feature snapshots (OK quality): {fs_ok}")
        
        # Feature snapshots with quality DEGRADED
        fs_deg = db.execute(text("""
            SELECT COUNT(*) FROM feature_snapshots
            WHERE quality_status = 'DEGRADED'
        """)).scalar()
        print(f"  Feature snapshots (DEGRADED quality): {fs_deg}")
    
    # Signal tracking with completed outcomes
    print("\n=== SIGNAL OUTCOMES (completed) ===")
    so = db.execute(text("""
        SELECT st.horizon, so.status, COUNT(*) as cnt
        FROM signal_outcomes so
        JOIN signal_tracking st ON st.id = so.tracking_id
        WHERE so.status != 'PENDING'
        GROUP BY st.horizon, so.status
        ORDER BY st.horizon, so.status
    """)).all()
    if so:
        for s in so:
            print(f"  Horizon {s.horizon}, {s.status}: {s.cnt}")
    else:
        print("  No completed signal outcomes yet")
    
    # Date range for training data
    print("\n=== TRAINING DATA DATE RANGE ===")
    dr = db.execute(text("""
        SELECT MIN(date) as first, MAX(date) as last, COUNT(*) as total
        FROM prices_daily
        WHERE status = 'FINAL'
    """)).first()
    print(f"  Price data: {dr.first} to {dr.last} ({dr.total} FINAL rows)")
    
    # Feature snapshot date range
    fs_dr = db.execute(text("""
        SELECT MIN(reference_date) as first, MAX(reference_date) as last, COUNT(*) as total
        FROM feature_snapshots
    """)).first()
    print(f"  Feature snapshots: {fs_dr.first} to {fs_dr.last} ({fs_dr.total} total)")
    
finally:
    db.close()