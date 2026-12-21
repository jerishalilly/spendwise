from flask import Flask, render_template, redirect, url_for, flash, request, send_file
from flask_login import LoginManager, login_user, logout_user, login_required, current_user
from flask_wtf import FlaskForm
from wtforms import StringField, PasswordField, SubmitField, FloatField, SelectField, DateField, TextAreaField
from wtforms.validators import DataRequired, Length, EqualTo, Regexp, ValidationError
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime, date, timedelta
from io import BytesIO
import qrcode
import re
from sqlalchemy import func

from config import Config
from models import db, User, Account, Expense, Deposit, Withdrawal, Budget, Transaction

app = Flask(__name__)
app.config.from_object(Config)
db.init_app(app)

login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = 'login'
login_manager.login_message = 'Please login to continue.'
login_manager.login_message_category = 'warning'


@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))


# ---------- Forms ----------
class RegisterForm(FlaskForm):
    username = StringField('Username', validators=[
        DataRequired(message='Username is required'),
        Length(min=3, max=20, message='Username must be 3-20 characters'),
        Regexp(r'^[A-Za-z0-9]+$', message='Username must contain only letters and numbers')
    ])
    phone = StringField('Phone Number', validators=[
        DataRequired(message='Phone number required'),
        Regexp(r'^[0-9]{10,15}$', message='Phone must be 10-15 digits')
    ])
    password = PasswordField('Password', validators=[
        DataRequired(message='Password is required'),
        Length(min=6, message='Password must be at least 6 characters')
    ])
    confirm_password = PasswordField('Confirm Password', validators=[
        DataRequired(message='Confirm your password'),
        EqualTo('password', message='Passwords must match')
    ])
    submit = SubmitField('Register')

    def validate_username(self, username):
        if User.query.filter_by(username=username.data).first():
            raise ValidationError('Username already taken. Try another.')


class LoginForm(FlaskForm):
    username = StringField('Username', validators=[DataRequired(message='Username required')])
    password = PasswordField('Password', validators=[DataRequired(message='Password required')])
    submit = SubmitField('Login')


class AccountForm(FlaskForm):
    name = StringField('Account Name', validators=[DataRequired(), Length(max=100)])
    account_type = SelectField('Account Type', choices=[
        ('Cash Account', 'Cash Account'),
        ('Bank Account', 'Bank Account'),
        ('Debit Card', 'Debit Card'),
        ('Savings Account', 'Savings Account')
    ], validators=[DataRequired()])
    initial_balance = FloatField('Initial Balance', validators=[DataRequired()])
    description = TextAreaField('Description')
    submit = SubmitField('Save Account')


class ExpenseForm(FlaskForm):
    title = StringField('Expense Title', validators=[DataRequired(), Length(max=150)])
    amount = FloatField('Amount', validators=[DataRequired()])
    category = SelectField('Category', choices=[
        ('Food', 'Food'), ('Transport', 'Transport'), ('Education', 'Education'),
        ('Shopping', 'Shopping'), ('Entertainment', 'Entertainment'),
        ('Medical', 'Medical'), ('Bills', 'Bills'), ('Other', 'Other')
    ], validators=[DataRequired()])
    account_id = SelectField('Account', coerce=int, validators=[DataRequired()])
    date = DateField('Date', validators=[DataRequired()], default=date.today)
    description = TextAreaField('Description')
    submit = SubmitField('Save Expense')


class DepositForm(FlaskForm):
    title = StringField('Deposit Title', validators=[DataRequired(), Length(max=150)])
    amount = FloatField('Deposit Amount', validators=[DataRequired()])
    account_id = SelectField('Select Account', coerce=int, validators=[DataRequired()])
    deposit_date = DateField('Deposit Date', validators=[DataRequired()], default=date.today)
    lock_duration = SelectField('Lock Duration', choices=[
        ('7 Days', '7 Days'),
        ('15 Days', '15 Days'),
        ('30 Days', '30 Days'),
        ('3 Months', '3 Months'),
        ('6 Months', '6 Months'),
        ('1 Year', '1 Year'),
        ('Custom', 'Custom Date')
    ], validators=[DataRequired()])
    custom_maturity = DateField('Custom Maturity Date (if Custom selected)', validators=[])
    submit = SubmitField('Deposit')


# ---------- Helpers ----------
def calculate_maturity(deposit_date, duration):
    if duration == '7 Days':
        return deposit_date + timedelta(days=7)
    elif duration == '15 Days':
        return deposit_date + timedelta(days=15)
    elif duration == '30 Days':
        return deposit_date + timedelta(days=30)
    elif duration == '3 Months':
        return deposit_date + timedelta(days=90)
    elif duration == '6 Months':
        return deposit_date + timedelta(days=180)
    elif duration == '1 Year':
        return deposit_date + timedelta(days=365)
    return None


def get_user_stats(user_id):
    accounts = Account.query.filter_by(user_id=user_id).all()
    cash_balance = sum(a.balance for a in accounts if a.account_type == 'Cash Account')
    card_balance = sum(a.balance for a in accounts if a.account_type == 'Debit Card')
    total_available = sum(a.balance for a in accounts)

    active_deposits = Deposit.query.filter_by(user_id=user_id, status='active').all()
    total_locked = sum(d.amount for d in active_deposits)

    total_deposit = db.session.query(func.coalesce(func.sum(Deposit.amount), 0)).filter(
        Deposit.user_id == user_id).scalar()
    total_deposit = float(total_deposit)

    today = date.today()
    month_start = today.replace(day=1)
    spend_this_month = db.session.query(func.coalesce(func.sum(Expense.amount), 0)).filter(
        Expense.user_id == user_id,
        Expense.date >= month_start
    ).scalar()
    spend_this_month = float(spend_this_month)

    month_str = today.strftime('%Y-%m')
    budget_obj = Budget.query.filter_by(user_id=user_id, month=month_str, category='All').first()
    monthly_budget = budget_obj.amount if budget_obj else 0.0
    remaining_budget = max(monthly_budget - spend_this_month, 0)

    total_savings = total_available + total_locked

    return {
        'total_savings': total_savings,
        'total_deposit': total_deposit,
        'spend_this_month': spend_this_month,
        'monthly_budget': monthly_budget,
        'remaining_budget': remaining_budget,
        'cash_balance': cash_balance,
        'card_balance': card_balance,
        'total_available': total_available,
        'total_locked': total_locked,
        'active_deposits_count': len(active_deposits)
    }


# ---------- Routes: Auth ----------
@app.route('/')
def index():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard'))
    return redirect(url_for('login'))


@app.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard'))
    form = RegisterForm()
    if form.validate_on_submit():
        hashed = generate_password_hash(form.password.data)
        user = User(
            username=form.username.data,
            password_hash=hashed,
            phone=form.phone.data
        )
        db.session.add(user)
        db.session.commit()
        flash('Registration successful! Please login.', 'success')
        return redirect(url_for('login'))
    return render_template('register.html', form=form)


@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard'))
    form = LoginForm()
    if form.validate_on_submit():
        user = User.query.filter_by(username=form.username.data).first()
        if user and check_password_hash(user.password_hash, form.password.data):
            login_user(user)
            flash('Welcome back, ' + user.username + '!', 'success')
            return redirect(url_for('dashboard'))
        else:
            flash('Invalid username or password.', 'danger')
    return render_template('login.html', form=form)


@app.route('/logout')
@login_required
def logout():
    logout_user()
    flash('You have been logged out.', 'info')
    return redirect(url_for('login'))


# ---------- Routes: Dashboard ----------
@app.route('/dashboard')
@login_required
def dashboard():
    stats = get_user_stats(current_user.id)
    recent_tx = Transaction.query.filter_by(user_id=current_user.id)\
        .order_by(Transaction.created_at.desc()).limit(8).all()

    labels = []
    expense_data = []
    today = date.today()
    for i in range(5, -1, -1):
        y = today.year
        m = today.month - i
        while m <= 0:
            m += 12
            y -= 1
        month_start = date(y, m, 1)
        if m == 12:
            next_month = date(y + 1, 1, 1)
        else:
            next_month = date(y, m + 1, 1)
        total = db.session.query(func.coalesce(func.sum(Expense.amount), 0)).filter(
            Expense.user_id == current_user.id,
            Expense.date >= month_start,
            Expense.date < next_month
        ).scalar()
        labels.append(month_start.strftime('%b %Y'))
        expense_data.append(float(total))

    return render_template('dashboard.html', stats=stats, recent_tx=recent_tx,
                           chart_labels=labels, chart_data=expense_data)


# ---------- Routes: Accounts ----------
@app.route('/accounts')
@login_required
def accounts():
    accs = Account.query.filter_by(user_id=current_user.id).order_by(Account.created_at.desc()).all()
    return render_template('accounts.html', accounts=accs)


@app.route('/accounts/add', methods=['GET', 'POST'])
@login_required
def add_account():
    form = AccountForm()
    if form.validate_on_submit():
        acc = Account(
            user_id=current_user.id,
            name=form.name.data,
            account_type=form.account_type.data,
            initial_balance=form.initial_balance.data,
            balance=form.initial_balance.data,
            description=form.description.data or ''
        )
        db.session.add(acc)
        db.session.commit()
        flash('Account added successfully!', 'success')
        return redirect(url_for('accounts'))
    return render_template('add_account.html', form=form)


@app.route('/accounts/edit/<int:id>', methods=['GET', 'POST'])
@login_required
def edit_account(id):
    acc = Account.query.filter_by(id=id, user_id=current_user.id).first_or_404()
    form = AccountForm(obj=acc)
    if form.validate_on_submit():
        acc.name = form.name.data
        acc.account_type = form.account_type.data
        diff = form.initial_balance.data - acc.initial_balance
        acc.initial_balance = form.initial_balance.data
        acc.balance = acc.balance + diff
        if acc.balance < 0:
            flash('Adjustment would make balance negative. Not allowed.', 'danger')
            db.session.rollback()
            return redirect(url_for('edit_account', id=id))
        acc.description = form.description.data or ''
        db.session.commit()
        flash('Account updated!', 'success')
        return redirect(url_for('accounts'))
    return render_template('edit_account.html', form=form, account=acc)


@app.route('/accounts/delete/<int:id>', methods=['POST'])
@login_required
def delete_account(id):
    acc = Account.query.filter_by(id=id, user_id=current_user.id).first_or_404()
    if Expense.query.filter_by(account_id=id).first():
        flash('Cannot delete: account has expenses. Delete them first.', 'danger')
        return redirect(url_for('accounts'))
    if Deposit.query.filter_by(account_id=id, status='active').first():
        flash('Cannot delete: account has active deposits.', 'danger')
        return redirect(url_for('accounts'))
    db.session.delete(acc)
    db.session.commit()
    flash('Account deleted.', 'info')
    return redirect(url_for('accounts'))


# ---------- Routes: Expenses ----------
@app.route('/expenses')
@login_required
def expenses():
    items = Expense.query.filter_by(user_id=current_user.id)\
        .order_by(Expense.date.desc()).all()
    return render_template('expenses.html', expenses=items)


@app.route('/expenses/add', methods=['GET', 'POST'])
@login_required
def add_expense():
    form = ExpenseForm()
    accs = Account.query.filter_by(user_id=current_user.id).all()
    form.account_id.choices = [(a.id, f"{a.name} (₹{a.balance:.2f})") for a in accs]
    if form.validate_on_submit():
        acc = Account.query.filter_by(id=form.account_id.data, user_id=current_user.id).first()
        if not acc:
            flash('Invalid account.', 'danger')
            return redirect(url_for('add_expense'))
        if form.amount.data <= 0:
            flash('Amount must be positive.', 'danger')
            return redirect(url_for('add_expense'))
        if acc.balance < form.amount.data:
            flash('Insufficient balance in selected account.', 'danger')
            return redirect(url_for('add_expense'))

        try:
            exp = Expense(
                user_id=current_user.id,
                account_id=acc.id,
                title=form.title.data,
                amount=form.amount.data,
                category=form.category.data,
                date=form.date.data,
                description=form.description.data or ''
            )
            acc.balance -= form.amount.data
            db.session.add(exp)
            db.session.add(Transaction(
                user_id=current_user.id,
                account_id=acc.id,
                title=form.title.data,
                category=form.category.data,
                tx_type='expense',
                amount=form.amount.data,
                date=form.date.data,
                status='Completed'
            ))
            db.session.commit()
            flash('Expense added successfully!', 'success')
            return redirect(url_for('expenses'))
        except Exception as e:
            db.session.rollback()
            flash('Error: ' + str(e), 'danger')
    return render_template('add_expense.html', form=form)


@app.route('/expenses/edit/<int:id>', methods=['GET', 'POST'])
@login_required
def edit_expense(id):
    exp = Expense.query.filter_by(id=id, user_id=current_user.id).first_or_404()
    form = ExpenseForm(obj=exp)
    accs = Account.query.filter_by(user_id=current_user.id).all()
    form.account_id.choices = [(a.id, f"{a.name} (₹{a.balance:.2f})") for a in accs]
    if form.validate_on_submit():
        new_acc = Account.query.filter_by(id=form.account_id.data, user_id=current_user.id).first()
        if not new_acc:
            flash('Invalid account.', 'danger')
            return redirect(url_for('edit_expense', id=id))
        old_acc = Account.query.get(exp.account_id)
        old_acc.balance += exp.amount
        if new_acc.balance < form.amount.data:
            db.session.rollback()
            flash('Insufficient balance in selected account.', 'danger')
            return redirect(url_for('edit_expense', id=id))
        new_acc.balance -= form.amount.data
        exp.title = form.title.data
        exp.amount = form.amount.data
        exp.category = form.category.data
        exp.account_id = new_acc.id
        exp.date = form.date.data
        exp.description = form.description.data or ''
        db.session.commit()
        flash('Expense updated!', 'success')
        return redirect(url_for('expenses'))
    return render_template('edit_expense.html', form=form, expense=exp)


@app.route('/expenses/delete/<int:id>', methods=['POST'])
@login_required
def delete_expense(id):
    exp = Expense.query.filter_by(id=id, user_id=current_user.id).first_or_404()
    acc = Account.query.get(exp.account_id)
    if acc:
        acc.balance += exp.amount
    db.session.delete(exp)
    db.session.commit()
    flash('Expense deleted, amount refunded.', 'info')
    return redirect(url_for('expenses'))


# ---------- Routes: Savings / Deposits ----------
@app.route('/savings')
@login_required
def savings():
    all_dep = Deposit.query.filter_by(user_id=current_user.id)\
        .order_by(Deposit.deposit_date.desc()).all()
    active = [d for d in all_dep if d.status == 'active']
    matured = [d for d in all_dep if d.status == 'active' and d.maturity_date <= date.today()]
    stats = get_user_stats(current_user.id)
    return render_template('savings.html', deposits=all_dep, stats=stats,
                           matured_ids=[d.id for d in matured], today=date.today())


@app.route('/deposit', methods=['GET', 'POST'])
@login_required
def deposit():
    form = DepositForm()
    accs = Account.query.filter_by(user_id=current_user.id).all()
    form.account_id.choices = [(a.id, f"{a.name} (₹{a.balance:.2f})") for a in accs]
    if form.validate_on_submit():
        acc = Account.query.filter_by(id=form.account_id.data, user_id=current_user.id).first()
        if not acc:
            flash('Invalid account.', 'danger')
            return redirect(url_for('deposit'))
        if form.amount.data <= 0:
            flash('Amount must be positive.', 'danger')
            return redirect(url_for('deposit'))
        if acc.balance < form.amount.data:
            flash('Insufficient balance.', 'danger')
            return redirect(url_for('deposit'))

        dep_date = form.deposit_date.data
        if form.lock_duration.data == 'Custom':
            if not form.custom_maturity.data:
                flash('Enter custom maturity date.', 'danger')
                return redirect(url_for('deposit'))
            maturity = form.custom_maturity.data
            if maturity <= dep_date:
                flash('Maturity date must be after deposit date.', 'danger')
                return redirect(url_for('deposit'))
        else:
            maturity = calculate_maturity(dep_date, form.lock_duration.data)
            if not maturity:
                flash('Invalid duration.', 'danger')
                return redirect(url_for('deposit'))

        try:
            acc.balance -= form.amount.data
            dep = Deposit(
                user_id=current_user.id,
                account_id=acc.id,
                title=form.title.data,
                amount=form.amount.data,
                deposit_date=dep_date,
                maturity_date=maturity,
                lock_duration=form.lock_duration.data,
                status='active'
            )
            db.session.add(dep)
            db.session.add(Transaction(
                user_id=current_user.id,
                account_id=acc.id,
                title='Deposit: ' + form.title.data,
                category='Savings',
                tx_type='deposit',
                amount=form.amount.data,
                date=dep_date,
                status='Locked'
            ))
            db.session.commit()
            flash('Savings deposit created! Funds locked until ' + maturity.strftime('%d %b %Y'), 'success')
            return redirect(url_for('savings'))
        except Exception as e:
            db.session.rollback()
            flash('Error: ' + str(e), 'danger')
    return render_template('deposit.html', form=form)


@app.route('/savings/withdraw/<int:id>', methods=['POST'])
@login_required
def withdraw_deposit(id):
    dep = Deposit.query.filter_by(id=id, user_id=current_user.id).first_or_404()
    if dep.status != 'active':
        flash('This deposit is already withdrawn.', 'warning')
        return redirect(url_for('savings'))
    if dep.maturity_date > date.today():
        flash('Cannot withdraw before maturity date (' + dep.maturity_date.strftime('%d %b %Y') + ').', 'danger')
        return redirect(url_for('savings'))

    try:
        acc = Account.query.get(dep.account_id)
        if not acc:
            flash('Account not found.', 'danger')
            return redirect(url_for('savings'))
        acc.balance += dep.amount
        dep.status = 'withdrawn'
        dep.withdrawn_at = datetime.utcnow()
        db.session.add(Withdrawal(
            user_id=current_user.id,
            deposit_id=dep.id,
            account_id=acc.id,
            amount=dep.amount,
            date=date.today()
        ))
        db.session.add(Transaction(
            user_id=current_user.id,
            account_id=acc.id,
            title='Withdrawal: ' + dep.title,
            category='Savings',
            tx_type='withdrawal',
            amount=dep.amount,
            date=date.today(),
            status='Completed'
        ))
        db.session.commit()
        flash('Withdrawn ₹' + f'{dep.amount:.2f}' + ' successfully!', 'success')
    except Exception as e:
        db.session.rollback()
        flash('Error: ' + str(e), 'danger')
    return redirect(url_for('savings'))


# ---------- Routes: Budget ----------
@app.route('/budget', methods=['GET', 'POST'])
@login_required
def budget():
    month_str = request.args.get('month', date.today().strftime('%Y-%m'))
    if request.method == 'POST':
        name = request.form.get('name')
        amount = request.form.get('amount')
        month = request.form.get('month')
        category = request.form.get('category', 'All')
        try:
            amount = float(amount)
            if amount <= 0:
                raise ValueError
            b = Budget(
                user_id=current_user.id,
                name=name,
                amount=amount,
                month=month,
                category=category
            )
            db.session.add(b)
            db.session.commit()
            flash('Budget set!', 'success')
            return redirect(url_for('budget', month=month))
        except Exception:
            flash('Invalid budget data.', 'danger')
            return redirect(url_for('budget'))

    budgets = Budget.query.filter_by(user_id=current_user.id, month=month_str).all()
    year, month = map(int, month_str.split('-'))
    month_start = date(year, month, 1)
    next_month = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)

    total_budget = sum(b.amount for b in budgets if b.category == 'All')
    total_spent = db.session.query(func.coalesce(func.sum(Expense.amount), 0)).filter(
        Expense.user_id == current_user.id,
        Expense.date >= month_start,
        Expense.date < next_month
    ).scalar()
    total_spent = float(total_spent)
    remaining = max(total_budget - total_spent, 0)
    percent = 0
    if total_budget > 0:
        percent = min((total_spent / total_budget) * 100, 100)

    return render_template('budget.html', budgets=budgets, month_str=month_str,
                           total_budget=total_budget, total_spent=total_spent,
                           remaining=remaining, percent=percent)


@app.route('/budget/delete/<int:id>', methods=['POST'])
@login_required
def delete_budget(id):
    b = Budget.query.filter_by(id=id, user_id=current_user.id).first_or_404()
    db.session.delete(b)
    db.session.commit()
    flash('Budget removed.', 'info')
    return redirect(url_for('budget', month=b.month))


# ---------- Routes: History ----------
@app.route('/history')
@login_required
def history():
    search = request.args.get('search', '').strip()
    category = request.args.get('category', '').strip()
    sort = request.args.get('sort', 'newest')
    tx_type = request.args.get('type', '').strip()

    q = Transaction.query.filter_by(user_id=current_user.id)
    if search:
        q = q.filter(Transaction.title.ilike(f'%{search}%'))
    if category:
        q = q.filter(Transaction.category == category)
    if tx_type:
        q = q.filter(Transaction.tx_type == tx_type)
    if sort == 'oldest':
        q = q.order_by(Transaction.date.asc(), Transaction.id.asc())
    else:
        q = q.order_by(Transaction.date.desc(), Transaction.id.desc())

    transactions = q.all()
    categories = ['Food', 'Transport', 'Education', 'Shopping', 'Entertainment',
                  'Medical', 'Bills', 'Other', 'Savings']
    return render_template('history.html', transactions=transactions,
                           categories=categories, search=search,
                           category=category, sort=sort, tx_type=tx_type)


# ---------- Routes: Profile ----------
@app.route('/profile', methods=['GET', 'POST'])
@login_required
def profile():
    if request.method == 'POST':
        action = request.form.get('action')
        if action == 'update_info':
            username = request.form.get('username', '').strip()
            phone = request.form.get('phone', '').strip()
            if not re.match(r'^[A-Za-z0-9]{3,20}$', username):
                flash('Invalid username (3-20 letters/numbers).', 'danger')
            elif not re.match(r'^[0-9]{10,15}$', phone):
                flash('Invalid phone number.', 'danger')
            else:
                existing = User.query.filter(User.username == username, User.id != current_user.id).first()
                if existing:
                    flash('Username already taken.', 'danger')
                else:
                    current_user.username = username
                    current_user.phone = phone
                    db.session.commit()
                    flash('Profile updated!', 'success')
            return redirect(url_for('profile'))

        elif action == 'change_password':
            old = request.form.get('old_password')
            new = request.form.get('new_password')
            confirm = request.form.get('confirm_password')
            if not check_password_hash(current_user.password_hash, old):
                flash('Current password is incorrect.', 'danger')
            elif len(new) < 6:
                flash('New password must be at least 6 characters.', 'danger')
            elif new != confirm:
                flash('New passwords do not match.', 'danger')
            else:
                current_user.password_hash = generate_password_hash(new)
                db.session.commit()
                flash('Password changed successfully.', 'success')
            return redirect(url_for('profile'))

    accounts = Account.query.filter_by(user_id=current_user.id).all()
    return render_template('profile.html', accounts=accounts)


# ---------- QR Code ----------
@app.route('/qr/<int:account_id>')
@login_required
def qr_code(account_id):
    acc = Account.query.filter_by(id=account_id, user_id=current_user.id).first_or_404()
    data = f"SpendWise Demo QR\nAccount: {acc.name}\nType: {acc.account_type}\nOwner: {current_user.username}\nBalance: Rs {acc.balance:.2f}\nNote: Demo only"
    img = qrcode.make(data)
    buf = BytesIO()
    img.save(buf, format='PNG')
    buf.seek(0)
    return send_file(buf, mimetype='image/png',
                     download_name=f'spendwise_{acc.id}_qr.png')


# ---------- DB init ----------
with app.app_context():
    db.create_all()


if __name__ == '__main__':
    app.run(host="0.0.0.0", port=5000, debug=False)