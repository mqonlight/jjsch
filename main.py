import os
import re
import asyncio
import threading
import datetime
import aiohttp
import discord
from discord.ext import commands
from flask import Flask
from supabase import create_client, Client

# --- 1. FLASK KEEP-ALIVE WEBSERVER ---
app = Flask("")

@app.route("/")
def home():
    return "Utility Bot is alive!"

def run_flask():
    port = int(os.environ.get("PORT", 8080))
    app.run(host="0.0.0.0", port=port)

def keep_alive():
    t = threading.Thread(target=run_flask, daemon=True)
    t.start()

# --- 2. SUPABASE DATABASE SETUP ---
SUPABASE_URL = os.environ.get("SUPABASE_URL")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY")

if not SUPABASE_URL or not SUPABASE_KEY:
    print("⚠️ WARNING: SUPABASE_URL or SUPABASE_KEY is missing!")

supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY)

# --- 3. DISCORD BOT SETUP ---
intents = discord.Intents.default()
intents.message_content = True
intents.members = True

bot = commands.Bot(command_prefix=["+", "?"], intents=intents)

BANNER_URL = "https://i.imgur.com/0yNuy7m.gif"
VERIFIED_ROLE_ID = 1577024133789655311
TRYOUT_CHANNEL_ID = 1576613715392860231
TRYOUT_COOLDOWN_ROLE_ID = 1586397551035154573
BOOSTER_CHANNEL_ID = 1545402811179860088

ALLOWED_MUTE_ROLES = [1577681062069276823, 1577006332584923308, 1577003047278747708, 1577004396741664798]
ALLOWED_WARN_ROLES = [1577681062069276823, 1577006332584923308, 1577003047278747708, 1577004396741664798]
ALLOWED_BAN_ROLES = [1577681062069276823, 1577006332584923308, 1577005733567008869]
ALLOWED_KICK_ROLES = [1577681062069276823, 1577006332584923308, 1577005733567008869]
ALLOWED_ROLE_COMMAND_ROLES = [1577681062069276823, 1577005733567008869, 1577681062069276823]

ACHIEVEMENT_ROLES = {
    1576650294324895864: {
        "title": "Special Grade 1!",
        "rarity": "1%",
        "description": "Receive the Second Best Grade",
        "image_url": "https://preview.redd.it/couldnt-sukuna-use-his-flames-in-other-ways-v0-wemf6a96yu6e1.jpeg?auto=webp&s=fee938a51d9544a98bd1a2f3663a97ca3f40add2"
    }
}

ROLE_MAP = {
    "special grade 1": 1576650294324895864,
    "spg1": 1576650294324895864,
    "grade 1": 1576649915864580166,
    "g1": 1576649915864580166,
    "semi grade 1": 1576650010379157554,
    "semi-grade 1": 1576650010379157554,
    "semi g1": 1576650010379157554,
    "sg1": 1576650010379157554,
    "grade 2": 1576650065014161528,
    "g2": 1576650065014161528,
    "grade 3": 1576650117912592504,
    "g3": 1576650117912592504,
    "grade 4": 1576650172140748931,
    "g4": 1576650172140748931,
    "high": 1545865872726298669,
    "mid": 1545865872726298668,
    "low": 1545865872726298667,
    "strong": 1545865872726298666,
    "stable": 1545865872726298665,
    "weak": 1545865872726298664,
}
ALL_TRYOUT_ROLE_IDS = set(ROLE_MAP.values())

sniped_messages = {}
edited_messages = {}

# --- 4. HELPER FUNCTIONS ---
def check_has_roles(ctx, role_ids):
    if ctx.author.guild_permissions.administrator:
        return True
    return any(r.id in role_ids for r in ctx.author.roles)

def log_mod_action(action: str, target_id: int, mod_id: int, reason: str):
    timestamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    supabase.table("mod_logs").insert({
        "action": action,
        "target_id": target_id,
        "mod_id": mod_id,
        "reason": reason,
        "timestamp": timestamp
    }).execute()

def parse_time(time_str: str) -> int:
    match = re.match(r"^(\d+)([smhd])?$", time_str.lower())
    if not match:
        return None
    val, unit = match.groups()
    val = int(val)
    if unit == "s" or not unit:
        return val
    elif unit == "m":
        return val * 60
    elif unit == "h":
        return val * 3600
    elif unit == "d":
        return val * 86400
    return None

async def get_roblox_data(username: str):
    async with aiohttp.ClientSession() as session:
        user_url = "https://users.roblox.com/v1/usernames/users"
        async with session.post(user_url, json={"usernames": [username]}) as resp:
            if resp.status != 200:
                return None, None
            u_data = await resp.json()
            if not u_data.get("data"):
                return None, None
            user_id = u_data["data"][0]["id"]

        thumb_url = f"https://thumbnails.roblox.com/v1/users/avatar-bust?userIds={user_id}&size=420x420&format=Png"
        async with session.get(thumb_url) as resp:
            avatar_url = None
            if resp.status == 200:
                t_data = await resp.json()
                if t_data.get("data"):
                    avatar_url = t_data["data"][0].get("imageUrl")
            
        return avatar_url, user_id

async def schedule_cooldown_removal(guild_id: int, user_id: int, delay_seconds: float):
    await asyncio.sleep(delay_seconds)
    guild = bot.get_guild(guild_id)
    if guild:
        member = guild.get_member(user_id)
        if member:
            cooldown_role = guild.get_role(TRYOUT_COOLDOWN_ROLE_ID)
            if cooldown_role and cooldown_role in member.roles:
                try:
                    await member.remove_roles(cooldown_role)
                except Exception as e:
                    print(f"Failed to remove cooldown role: {e}")
    supabase.table("cooldowns").delete().eq("user_id", user_id).execute()

async def restore_pending_cooldowns():
    now = datetime.datetime.now(datetime.timezone.utc).timestamp()
    res = supabase.table("cooldowns").select("user_id, guild_id, expiry_timestamp").execute()
    for row in res.data:
        user_id = row["user_id"]
        guild_id = row["guild_id"]
        expiry = row["expiry_timestamp"]
        remaining = expiry - now
        bot.loop.create_task(schedule_cooldown_removal(guild_id, user_id, max(0, remaining)))

# --- 5. BOT EVENTS ---
@bot.event
async def on_ready():
    print(f"Utility Bot ready as {bot.user.name}")
    try:
        synced = await bot.tree.sync()
        print(f"Synced {len(synced)} slash command(s).")
    except Exception as e:
        print(f"Failed to sync slash commands: {e}")
    await restore_pending_cooldowns()

@bot.event
async def on_command_error(ctx, error):
    if isinstance(error, commands.CommandOnCooldown):
        await ctx.send(f"⏳ **Rate limit protection:** Try again in {error.retry_after:.1f}s.", delete_after=5)

@bot.event
async def on_member_update(before: discord.Member, after: discord.Member):
    added_roles = set(after.roles) - set(before.roles)
    for role in added_roles:
        if role.id in ACHIEVEMENT_ROLES:
            ach = ACHIEVEMENT_ROLES[role.id]
            try:
                dm_embed = discord.Embed(
                    title=f"GG {after.display_name}, you just unlocked the achievement: {ach['title']} ({after.guild.name})",
                    color=discord.Color.blue()
                )
                dm_embed.add_field(name="ACHIEVEMENT UNLOCKED!", value=f"**{ach['title']}**\n`{ach['rarity']}` • {ach['description']}", inline=False)
                if ach.get("image_url"):
                    dm_embed.set_image(url=ach["image_url"])
                await after.send(content=f"GG {after.mention}, you just unlocked the achievement: **{ach['title']}**!", embed=dm_embed)
            except Exception as e:
                print(f"Could not DM user {after}: {e}")

@bot.event
async def on_message_delete(message: discord.Message):
    if message.author.bot or not message.content:
        return
    sniped_messages[message.channel.id] = {
        "content": message.content,
        "author": message.author,
        "time": message.created_at
    }

@bot.event
async def on_message_edit(before: discord.Message, after: discord.Message):
    if before.author.bot or before.content == after.content:
        return
    edited_messages[before.channel.id] = {
        "before": before.content,
        "after": after.content,
        "author": before.author,
        "time": datetime.datetime.now(datetime.timezone.utc)
    }

@bot.event
async def on_message(message: discord.Message):
    if message.type in [
        discord.MessageType.premium_guild_subscription,
        discord.MessageType.premium_guild_tier_1,
        discord.MessageType.premium_guild_tier_2,
        discord.MessageType.premium_guild_tier_3,
    ]:
        booster_channel = message.guild.get_channel(BOOSTER_CHANNEL_ID)
        if booster_channel:
            c = "<:connector:1545187663273926686>"
            embed = discord.Embed(
                title="Thanks for boosting the server! 💎",
                description=(
                    f"{c} **Booster:** {message.author.mention} (`@{message.author.name}`)\n"
                    f"{c} **Picture Perms:** Post images & media in text channels\n"
                    f"{c} **Custom Role:** Claim your own custom role & color\n"
                    f"{c} **Nickname:** Change your own server nickname\n"
                    f"{c} **Private Tryout:** Schedule your Tryout for a time that works for you\n"
                    f"{c} **Giveaways:** 2x multiplier on all server giveaways\n\n"
                    f"*Open a ticket to claim your custom role and perks!*"
                ),
                color=discord.Color.from_rgb(255, 255, 255)
            )
            embed.set_image(url=BANNER_URL)
            await booster_channel.send(embed=embed)

    if message.author.bot:
        return

    if message.channel.id == TRYOUT_CHANNEL_ID:
        content = message.content.strip()
        is_private = False

        if re.match(r"^PRIVATE\s+TRYOUT\b", content, re.IGNORECASE):
            is_private = True
            content = re.sub(r"^PRIVATE\s+TRYOUT\s*", "", content, flags=re.IGNORECASE)

        pattern = r"^<@!?(\d+)>\s+(special grade \d|semi-grade \d|semi grade \d|semi g1|grade \d|spg1|sg1|g1|g2|g3|g4)\s+(high|mid|low)\s+(strong|stable|weak)(?:\s+(.*))?$"
        match = re.match(pattern, content, re.IGNORECASE)

        if match:
            user_id, grade, tier, stability, _ = match.groups()
            member = message.guild.get_member(int(user_id))

            if member:
                roles_to_remove = [r for r in member.roles if r.id in ALL_TRYOUT_ROLE_IDS]
                if roles_to_remove:
                    await member.remove_roles(*roles_to_remove)

                roles_to_add = []
                for item in [grade, tier, stability]:
                    role_id = ROLE_MAP.get(item.lower())
                    if role_id:
                        role = message.guild.get_role(role_id)
                        if role and role not in roles_to_add:
                            roles_to_add.append(role)

                cooldown_role = message.guild.get_role(TRYOUT_COOLDOWN_ROLE_ID)
                if cooldown_role:
                    roles_to_add.append(cooldown_role)

                if roles_to_add:
                    await member.add_roles(*roles_to_add)
                    await message.add_reaction("✅")

                cooldown_days = 2 if is_private else 3
                duration_seconds = cooldown_days * 86400
                expiry_timestamp = datetime.datetime.now(datetime.timezone.utc).timestamp() + duration_seconds

                supabase.table("cooldowns").upsert({
                    "user_id": member.id,
                    "guild_id": message.guild.id,
                    "expiry_timestamp": expiry_timestamp
                }).execute()

                bot.loop.create_task(schedule_cooldown_removal(message.guild.id, member.id, duration_seconds))

    await bot.process_commands(message)

# --- 6. MODERATION COMMANDS (Rate-Limit Protected) ---
@bot.command(name="mute")
@commands.cooldown(1, 3, commands.BucketType.user)
async def mute(ctx: commands.Context, target: str = None, limit: str = None, *, reason: str = "No reason provided"):
    if not check_has_roles(ctx, ALLOWED_MUTE_ROLES):
        await ctx.send("❌ You don't have permission to use this command.")
        return

    if target is None:
        await ctx.send("Usage: `+mute @user [time, e.g. 10m] [reason]`")
        return

    try:
        member = await commands.MemberConverter().convert(ctx, target)
    except commands.BadArgument:
        await ctx.send("❌ Member not found in this server.")
        return

    parsed_duration = parse_time(limit) if limit else None
    if parsed_duration:
        await member.timeout(datetime.timedelta(seconds=parsed_duration), reason=reason)
        full_reason = f"[{limit}] {reason}"
        await ctx.send(f"🔇 **{member.display_name}** has been muted for {limit}. Reason: {reason}")
    else:
        full_reason = f"{limit} {reason}".strip() if limit else reason
        await member.timeout(datetime.timedelta(days=28), reason=full_reason)
        await ctx.send(f"🔇 **{member.display_name}** has been muted. Reason: {full_reason}")

    log_mod_action("MUTE", member.id, ctx.author.id, full_reason)

@bot.command(name="unmute")
@commands.cooldown(1, 3, commands.BucketType.user)
async def unmute(ctx: commands.Context, target: str = None, *, reason: str = "No reason provided"):
    if not check_has_roles(ctx, ALLOWED_MUTE_ROLES):
        await ctx.send("❌ You don't have permission to use this command.")
        return

    if target is None:
        await ctx.send("Usage: `+unmute @user [reason]`")
        return

    try:
        member = await commands.MemberConverter().convert(ctx, target)
    except commands.BadArgument:
        await ctx.send("❌ Member not found in this server.")
        return

    await member.timeout(None, reason=reason)
    await ctx.send(f"🔊 **{member.display_name}** has been unmuted. Reason: {reason}")
    log_mod_action("UNMUTE", member.id, ctx.author.id, reason)

@bot.command(name="warn")
@commands.cooldown(1, 3, commands.BucketType.user)
async def warn(ctx: commands.Context, target: str = None, *, reason: str = "No reason provided"):
    if not check_has_roles(ctx, ALLOWED_WARN_ROLES):
        await ctx.send("❌ You don't have permission to use this command.")
        return

    if target is None:
        await ctx.send("Usage: `+warn @user [reason]`")
        return

    try:
        member = await commands.MemberConverter().convert(ctx, target)
    except commands.BadArgument:
        await ctx.send("❌ Member not found in this server.")
        return

    try:
        await member.send(f"⚠️ You have been warned in **{ctx.guild.name}**. Reason: {reason}")
    except Exception:
        pass
    await ctx.send(f"⚠️ **{member.display_name}** has been warned. Reason: {reason}")
    log_mod_action("WARN", member.id, ctx.author.id, reason)

@bot.command(name="kick")
@commands.cooldown(1, 3, commands.BucketType.user)
async def kick(ctx: commands.Context, target: str = None, *, reason: str = "No reason provided"):
    if not check_has_roles(ctx, ALLOWED_KICK_ROLES):
        await ctx.send("❌ You don't have permission to use this command.")
        return

    if target is None:
        await ctx.send("Usage: `+kick @user [reason]`")
        return

    try:
        member = await commands.MemberConverter().convert(ctx, target)
    except commands.BadArgument:
        await ctx.send("❌ Member not found in this server.")
        return

    await member.kick(reason=reason)
    await ctx.send(f"👢 **{member.name}** has been kicked. Reason: {reason}")
    log_mod_action("KICK", member.id, ctx.author.id, reason)

@bot.command(name="ban")
@commands.cooldown(1, 3, commands.BucketType.user)
async def ban(ctx: commands.Context, target: str = None, *, reason: str = "No reason provided"):
    if not check_has_roles(ctx, ALLOWED_BAN_ROLES):
        await ctx.send("❌ You don't have permission to use this command.")
        return

    if target is None:
        await ctx.send("Usage: `+ban @user [reason]`")
        return

    try:
        user = await commands.UserConverter().convert(ctx, target)
    except commands.BadArgument:
        await ctx.send("❌ Invalid user or ID provided.")
        return

    await ctx.guild.ban(user, reason=reason)
    await ctx.send(f"🔨 **{user.name}** (`{user.id}`) has been banned. Reason: {reason}")
    log_mod_action("BAN", user.id, ctx.author.id, reason)

@bot.command(name="logs")
@commands.cooldown(1, 3, commands.BucketType.user)
async def user_logs(ctx: commands.Context, target: str = None):
    if not check_has_roles(ctx, ALLOWED_MUTE_ROLES):
        await ctx.send("❌ You don't have permission to view logs.")
        return

    if target is None:
        await ctx.send("Usage: `+logs @user`")
        return

    try:
        user = await commands.UserConverter().convert(ctx, target)
    except commands.BadArgument:
        await ctx.send("❌ User not found.")
        return

    res = supabase.table("mod_logs").select("action, mod_id, reason, timestamp").eq("target_id", user.id).order("log_id", desc=True).limit(15).execute()

    if not res.data:
        await ctx.send(f"📋 No moderation history found for **{user.name}**.")
        return

    embed = discord.Embed(
        title=f"📋 Moderation History for {user.name} (`{user.id}`)",
        color=discord.Color.red()
    )

    for row in res.data:
        mod_user = bot.get_user(row["mod_id"])
        mod_name = mod_user.mention if mod_user else f"ID: {row['mod_id']}"
        embed.add_field(
            name=f"[{row['action']}] — {row['timestamp']}",
            value=f"**By:** {mod_name}\n**Reason:** {row['reason']}",
            inline=False
        )

    await ctx.send(embed=embed)

@bot.command(name="modlogs")
@commands.cooldown(1, 3, commands.BucketType.user)
async def mod_logs_cmd(ctx: commands.Context, target: str = None):
    if not check_has_roles(ctx, ALLOWED_MUTE_ROLES):
        await ctx.send("❌ You don't have permission to view staff modlogs.")
        return

    if target is None:
        target_user = ctx.author
    else:
        try:
            target_user = await commands.UserConverter().convert(ctx, target)
        except commands.BadArgument:
            await ctx.send("❌ Staff member not found.")
            return

    res = supabase.table("mod_logs").select("action, target_id, reason, timestamp").eq("mod_id", target_user.id).order("log_id", desc=True).limit(15).execute()

    if not res.data:
        await ctx.send(f"📋 No recorded moderation actions by **{target_user.name}**.")
        return

    embed = discord.Embed(
        title=f"🛡️ Staff Mod Action History for {target_user.name}",
        color=discord.Color.blue()
    )

    for row in res.data:
        target_user_obj = bot.get_user(row["target_id"])
        target_name = target_user_obj.mention if target_user_obj else f"ID: {row['target_id']}"
        embed.add_field(
            name=f"[{row['action']}] — {row['timestamp']}",
            value=f"**Target:** {target_name}\n**Reason:** {row['reason']}",
            inline=False
        )

    await ctx.send(embed=embed)

@bot.command(name="role")
@commands.cooldown(1, 3, commands.BucketType.user)
async def role_cmd(ctx: commands.Context, target: str = None, role: discord.Role = None):
    if not check_has_roles(ctx, ALLOWED_ROLE_COMMAND_ROLES):
        await ctx.send("❌ You don't have permission to use this command.")
        return

    if target is None or role is None:
        await ctx.send("Usage: `?role <user_id_or_mention> <role_id_or_mention>`")
        return

    try:
        member = await commands.MemberConverter().convert(ctx, target)
    except commands.BadArgument:
        await ctx.send("❌ Member not found in this server.")
        return

    if role in member.roles:
        await member.remove_roles(role)
        action = "Removed"
    else:
        await member.add_roles(role)
        action = "Added"

    embed = discord.Embed(
        description=f"✅ {action} role {role.mention} from **{member.name}**",
        color=discord.Color.dark_gray()
    )
    await ctx.send(embed=embed)

# --- 7. UTILITY PREFIX COMMANDS ---
@bot.command(name="snipe")
@commands.cooldown(1, 3, commands.BucketType.user)
async def snipe(ctx: commands.Context):
    sniped = sniped_messages.get(ctx.channel.id)
    if not sniped:
        await ctx.send("There's nothing to snipe!")
        return
    embed = discord.Embed(description=sniped["content"], color=discord.Color.red(), timestamp=sniped["time"])
    embed.set_author(name=f"Deleted by {sniped['author'].display_name}", icon_url=sniped['author'].display_avatar.url)
    await ctx.send(embed=embed)

@bot.command(name="editsnipe")
@commands.cooldown(1, 3, commands.BucketType.user)
async def editsnipe(ctx: commands.Context):
    edited = edited_messages.get(ctx.channel.id)
    if not edited:
        await ctx.send("No recently edited messages found!")
        return
    embed = discord.Embed(color=discord.Color.orange(), timestamp=edited["time"])
    embed.set_author(name=f"Edited by {edited['author'].display_name}", icon_url=edited['author'].display_avatar.url)
    embed.add_field(name="Before", value=edited["before"], inline=False)
    embed.add_field(name="After", value=edited["after"], inline=False)
    await ctx.send(embed=embed)

@bot.command(name="pfp")
@commands.cooldown(1, 3, commands.BucketType.user)
async def pfp(ctx: commands.Context, target: str = None):
    if target:
        try:
            member = await commands.MemberConverter().convert(ctx, target)
        except commands.BadArgument:
            await ctx.send("❌ Member not found.")
            return
    else:
        member = ctx.author

    embed = discord.Embed(title=f"{member.display_name}'s Avatar", color=discord.Color.blue())
    embed.set_image(url=member.display_avatar.url)
    await ctx.send(embed=embed)

@bot.command(name="banner")
@commands.cooldown(1, 3, commands.BucketType.user)
async def banner(ctx: commands.Context, target: str = None):
    if target:
        try:
            member = await commands.MemberConverter().convert(ctx, target)
        except commands.BadArgument:
            await ctx.send("❌ Member not found.")
            return
    else:
        member = ctx.author

    user = await bot.fetch_user(member.id)
    if not user.banner:
        await ctx.send(f"{member.display_name} doesn't have a banner!")
        return
    embed = discord.Embed(title=f"{member.display_name}'s Banner", color=discord.Color.blue())
    embed.set_image(url=user.banner.url)
    await ctx.send(embed=embed)

@bot.command(name="lock")
@commands.has_permissions(administrator=True)
async def lock(ctx: commands.Context):
    role = ctx.guild.get_role(VERIFIED_ROLE_ID)
    if not role:
        await ctx.send("❌ Verified role not found!")
        return
    await ctx.channel.set_permissions(role, send_messages=False)
    await ctx.send("🔒 Channel locked for Verified members.")

@bot.command(name="unlock")
@commands.has_permissions(administrator=True)
async def unlock(ctx: commands.Context):
    role = ctx.guild.get_role(VERIFIED_ROLE_ID)
    if not role:
        await ctx.send("❌ Verified role not found!")
        return
    await ctx.channel.set_permissions(role, send_messages=True)
    await ctx.send("🔓 Channel unlocked for Verified members.")

@bot.command(name="embed")
@commands.has_permissions(administrator=True)
async def embed(ctx: commands.Context, title: str, *, message: str):
    embed_msg = discord.Embed(title=title, description=message, color=discord.Color.blue())
    await ctx.message.delete()
    await ctx.send(embed_msg)

# --- 8. PROFILE REGISTRATION SLASH COMMANDS ---
@bot.tree.command(name="register", description="Register your Roblox profile")
async def register(interaction: discord.Interaction, roblox_username: str, region: str, country: str, clan: str = "None"):
    await interaction.response.defer()
    avatar_url, roblox_id = await get_roblox_data(roblox_username)
    if not roblox_id:
        await interaction.followup.send("❌ Invalid Roblox username.", ephemeral=True)
        return

    supabase.table("players").upsert({
        "discord_id": interaction.user.id,
        "roblox_username": roblox_username,
        "region": region,
        "country": country,
        "clan_name": clan
    }).execute()

    embed = discord.Embed(title="✅ Registration Successful", color=discord.Color.green())
    embed.add_field(name="Profile Linked", value=f"**{roblox_username}**", inline=False)
    if avatar_url:
        embed.set_thumbnail(url=avatar_url)
    await interaction.followup.send(embed=embed)

@bot.tree.command(name="view_player", description="View a player's profile card")
async def view_player(interaction: discord.Interaction, user: discord.Member):
    await interaction.response.defer()
    res = supabase.table("players").select("roblox_username, grade, region, country, clan_name").eq("discord_id", user.id).execute()
    
    if not res.data:
        await interaction.followup.send("❌ User not registered.", ephemeral=True)
        return

    row = res.data[0]
    r_user = row["roblox_username"]
    grade = row["grade"]
    region = row["region"]
    country = row["country"]
    clan_name = row["clan_name"]

    avatar_url, _ = await get_roblox_data(r_user)
    embed = discord.Embed(title=f"**{r_user}**", color=discord.Color.dark_theme())
    embed.add_field(name="Discord", value=user.mention, inline=False)
    embed.add_field(name="Grade", value=grade, inline=False)
    embed.add_field(name="Region", value=f"🌐 {region}", inline=False)
    embed.add_field(name="Country", value=country, inline=False)
    embed.add_field(name="Clan", value=clan_name, inline=False)
    if avatar_url:
        embed.set_thumbnail(url=avatar_url)
    await interaction.followup.send(embed=embed)

# --- 9. START BOT ---
keep_alive()
token = os.environ.get("DISCORD_TOKEN") or os.environ.get("UTILITY_TOKEN")
bot.run(token)
