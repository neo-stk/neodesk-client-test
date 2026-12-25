//! `may_sign_in <account>`: whether the app would open a session as the
//! account, asked with its own file (sign_in_allowed.rs of neodesk-client,
//! copied next to this one).
mod sign_in_allowed;

fn main() {
    let name = std::env::args().nth(1).expect("an account");
    let said = sign_in_allowed::sign_in_allowed(&name);
    println!("{said:?}");
    std::process::exit(said.is_err() as i32);
}
