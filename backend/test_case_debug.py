from sqlalchemy import func, case
try:
    c = case([(True, 1)], else_=0)
    print(f"Case object created: {c}")
except TypeError as e:
    print(f"TypeError on case creation: {e}")

try:
    s = func.sum(case([(True, 1)], else_=0))
    print(f"Sum object created: {s}")
except TypeError as e:
    print(f"TypeError on sum creation: {e}")
